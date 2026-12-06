// Initialise the replica set and users (idempotent). Run with mongosh inside the mongodb
// container's network namespace: 127.0.0.1 is mongod's localhost, so on a fresh data volume the
// localhost exception allows rs.initiate() and creating the first user.
const fs = require("fs");
const secret = (name) => fs.readFileSync(`/secrets/${name}`, "utf8").trim();
const HOST = "mongodb:27017"; // replica set member name, as clients and mongot reach it

function waitFor(fn, what, seconds = 120) {
  for (let i = 0; i < seconds; i++) {
    try { if (fn()) return; } catch (e) { /* not ready yet */ }
    sleep(1000);
  }
  throw new Error(`timed out waiting for ${what}`);
}

const rootPw = secret("root_password");
const admin = db.getSiblingDB("admin");

// NotYetInitialized (94) on a fresh volume; once users exist this needs auth, so treat
// Unauthorized (13) as "already initiated".
let initiated = true;
try {
  admin.runCommand({ replSetGetStatus: 1 });
} catch (e) {
  if (e.code === 94) initiated = false;
  else if (e.code !== 13) throw e;
}
if (!initiated) {
  rs.initiate({ _id: "rs0", members: [{ _id: 0, host: HOST }] });
  print("replica set initiated");
}
waitFor(() => admin.runCommand({ hello: 1 }).isWritablePrimary, "primary");

// First user through the localhost exception; afterwards authenticate as root.
try {
  admin.createUser({ user: "root", pwd: rootPw, roles: [{ role: "root", db: "admin" }] });
  print("root user created");
} catch (e) {
  if (![13, 51003].includes(e.code)) throw e; // users exist already / duplicate
}
try {
  admin.auth("root", rootPw);
} catch (e) {
  throw new Error(
    "cannot sign in as root: MONGODB_ROOT_PASSWORD differs from the password set on first start " +
    "(the root password is not rotated through .env; change it with mongosh, then update .env)"
  );
}

const want = {
  docrouter: [secret("app_password"), [{ role: "readWriteAnyDatabase", db: "admin" }, { role: "dbAdminAnyDatabase", db: "admin" }]],
  mongot: [secret("mongot_password"), [{ role: "searchCoordinator", db: "admin" }]],
};
const existing = new Set(admin.getUsers().users.map((u) => u.user));
for (const [user, [pwd, roles]] of Object.entries(want)) {
  if (existing.has(user)) {
    admin.updateUser(user, { pwd, roles }); // keeps passwords in step with the files
  } else {
    admin.createUser({ user, pwd, roles });
    print(`user ${user} created`);
  }
}
print("mongodb ready");
