# OrbStack

The project uses the standard `docker` and `docker compose` commands that OrbStack provides. Docker Desktop is not needed.

## Check the setup

```bash
orbctl start
docker context show
```

The second command should print `orbstack`. If it does not, run `docker context use orbstack`.

## Services

| Service | Address on the Mac | Image |
| --- | --- | --- |
| API | <http://localhost:8080> | built from `Dockerfile` |
| DynamoDB Local | <http://localhost:8000> | `amazon/dynamodb-local:3.3.2` |
| S3 and SQS emulator | <http://localhost:5566> | `motoserver/moto:5.2.7` |

There is also a `worker`, and a `provision` container that creates the table, buckets and queues and then exits.

Every port listens on `127.0.0.1` only. If a port is taken, change `KF_PORT_*` in `.env`, together with the matching endpoint URL. Port 5000 is avoided because macOS uses it for AirPlay.

## Daily use

```bash
make up      # build and start
make logs    # follow the logs
make down    # stop, and discard all local data
```

Everything belongs to the Compose project `knowledgeflow`. `make down` affects only that project, not other containers, networks or volumes in OrbStack.

## Problems

| Symptom | Solution |
| --- | --- |
| `failed to connect to the docker API` | OrbStack is not running: `orbctl start` |
| `Run "make setup" to create .env` | `.env` is missing |
| `/health/ready` reports `unavailable` after restarting one container | The emulators keep state in memory, so restarting one loses its resources. Run `make down up`. |
