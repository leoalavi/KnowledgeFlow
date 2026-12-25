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
| S3 (RustFS) | <http://localhost:5566> | `rustfs/rustfs:1.0.7` |
| SQS (ElasticMQ) | <http://localhost:9324> | `softwaremill/elasticmq:1.7.1` |

There is also a `worker`, and an `events` service that forwards S3 events to the queue. Two containers do their work and exit: `volumes` prepares the volumes, and `provision` creates the table, buckets and queues.

Every port listens on `127.0.0.1` only. If a port is taken, change `KF_PORT_*` in `.env`, together with the matching endpoint URL. Port 5000 is avoided because macOS uses it for AirPlay.

## Daily use

```bash
make up      # build and start
make logs    # follow the logs
make metrics # summarise the metrics, show queue lengths
make down    # stop, and keep the data
make reset   # stop, and DELETE all local data of this project
```

Everything belongs to the Compose project `knowledgeflow`: its containers, its network, and the volumes `knowledgeflow_dynamodb`, `knowledgeflow_s3` and `knowledgeflow_sqs`. Neither command touches other projects in OrbStack.

`make load-test` and `make crash-test` create a second project, `knowledgeflow-measure`, on other ports, and delete it afterwards.

More workers: `docker compose up --detach --scale worker=4 worker`.

## Problems

| Symptom | Solution |
| --- | --- |
| `failed to connect to the docker API` | OrbStack is not running: `orbctl start` |
| `Run "make setup" to create .env` | `.env` is missing |
| `port is already allocated` | Another program uses the port, or an old container of this project is left: `docker compose down --remove-orphans` |
| `worker` is `unhealthy` | It has not polled for three minutes. See `docker compose logs worker`. |
