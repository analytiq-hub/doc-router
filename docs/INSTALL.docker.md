# Docker Setup

## Linux

### Run docker-compose
* At the root of the project, set up environment variables in `.env` per example at [.env.example](../.env.example)
* Build the container
  ```bash
  docker compose --build --no-cache
  ```
* Alternatively, pull the container from Docker Hub:
  ```bash
  docker compose pull
  ```
* You can run the container with embedded MongoDB with the following command:
  ```bash
  docker compose --profile with-mongodb up
  ```
* Or, you can set the `MONGODB_URI` environment variable to point to a remote MongoDB server and run without embedded MongoDB with the following command:
  ```bash
  docker compose --profile default up
  ```
* The application will be available at [http://localhost:3000](http://localhost:3000)
* When restarting the application, run `docker compose down --profile with-mongodb`, or `docker compose down --profile default` first.

### Email (optional)
DocRouter runs without email. In that mode self-registration is off, invitations show a link to
share (copy it from the invite dialog), and admins create users under Settings → Users.

To send invitation and verification emails, either:
* **SMTP** — sign in as a sysadmin, open **Settings → Email**, enter the server (host, port,
  encryption, username, password, from address), save, and use **Send test email**. Or seed the
  settings from `.env` with `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`,
  `SMTP_SECURITY` (see [env.md](./env.md)). Use port 587 or 465: outbound port 25 is often blocked
  (on EC2 by default).
* **Amazon SES** — set `SES_FROM_EMAIL` and provide AWS credentials (Settings → AWS or the
  default AWS credential chain).

`EMAIL_TRANSPORT=ses|smtp|none` forces the choice.

### Build the container and push it to Docker Hub
* At the root of the project, run
  ```bash
  docker build -t analytiq-hub/doc-router:latest .
  docker login
  docker push analytiq-hub/doc-router:latest
  ```