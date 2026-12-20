# Local Development Setup

## Linux
* MongoDB setup
  * [Install MongoDB](https://medium.com/@nkav2447/how-to-download-and-install-mongodb-on-fedora-40-2db148a7c2f0)
  * [Install MongoDB Compass](https://www.mongodb.com/try/download/compass)
  * Create a `dev` database
* Create a `.env` file at the project root, taking [.env.example.local](.env.example.local) as a template
  * For production, point MONGODB_URI to your production MongoDB server, and set ENV to `prod`.
* Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and Node.js 24 (with `npm`)
* Set up, from the top of the project directory:
  ```bash
  uv run init
  ```
  `uv run` installs the Python dependencies (`uv.lock`) into `.venv` at the project root before every
  command; `init` adds the TypeScript packages and the flows Code node runtime.
* The frontend gets its config from the top-level `.env` (`uv run dev` copies it to
  `packages/typescript/frontend/.env.local`)

### Using `uv run dev`
* From the top of the project directory, run `uv run dev`: it runs the migrations, then FastAPI, the
  worker and Vite (`start-all.sh`)

### Manually starting each process
* Open three terminals
* Start the back end
  ```bash
  cd packages/python
  uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
  ```
* In a separate shell, start the workers
  ```bash
  cd packages/python/worker
  uv run python worker.py
  ```
* Open [http://localhost:8000/docs](http://localhost:8000/docs) to experiment with the FastAPI

* Start the front end
  ```bash
  cd packages/typescript/frontend
  npm run dev
  ```

## Macbook
Under construction.
* MongoDB setup
  * [Install MongoDB](https://www.mongodb.com/docs/manual/tutorial/install-mongodb-on-os-x/)
  * [Install MongoDB Compass](https://www.mongodb.com/try/download/compass)
  * Create a `dev` database
* Backend
  * `brew install uv` (uv installs a Python 3.12 to 3.14 if none is found)
  * The rest is the same as for Linux
* Frontend
  * Same as for Linux

## Changing log levels
* The default log level is `INFO`.
* To change the log level, set the `LOG_LEVEL` environment variable to the desired level.
  * `export LOG_LEVEL=DEBUG`
* The log level can only be set in the environment, not in the `.env` file.
