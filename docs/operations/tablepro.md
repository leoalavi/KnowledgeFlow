# TablePro

TablePro can browse the jobs table in DynamoDB Local. These steps follow the TablePro documentation for version 0.92.

> **Verified:** listing tables, describing the table, scanning it, and the first query below, sent from the Mac to the same address. **Not verified:** the clicks in TablePro itself, because its DynamoDB driver is a separate download and was not installed.

## Connect

1. Start the database with `make up`.
2. In TablePro, create a connection and choose **DynamoDB**. The first time, click **Install and Continue** to install the driver.
3. Fill in the form:

| Field | Value |
| --- | --- |
| Name | `KnowledgeFlow local` |
| Auth Method | **DynamoDB Local (no credentials)** |
| AWS Region | `ap-southeast-2` |
| Custom Endpoint | Leave empty. If you changed `KF_PORT_DYNAMODB`, enter `http://localhost:<port>`. |

4. Connect and open `knowledgeflow-local-jobs`. It has rows after you run `make demo`.

Do not choose **AWS Profile** for this connection. That would use your real AWS credentials.

## Useful queries

All jobs of one client:

```sql
SELECT * FROM "knowledgeflow-local-jobs" WHERE "PK" = 'CLIENT#client-alpha'
```

Newest five jobs, as the API reads them:

```json
Query {
  "TableName": "knowledgeflow-local-jobs",
  "KeyConditionExpression": "PK = :pk AND begins_with(SK, :job)",
  "ExpressionAttributeValues": { ":pk": { "S": "CLIENT#client-alpha" }, ":job": { "S": "JOB#" } },
  "ScanIndexForward": false,
  "Limit": 5
}
```

## Good to know

- The status bar shows whether a request was a **Query** or a **Scan**. On AWS, a scan is charged for the whole table.
- Edits skip the state machine. Changing `status` by hand can create a job that the application would never produce.
- The data is kept in the volume `knowledgeflow_dynamodb`. Items with `entity` set to `rate` are request counters.
- Local passwords do not exist. DynamoDB Local accepts any credentials whose access key has only letters and digits.
- S3 objects and queue messages are not in DynamoDB. `make metrics` shows the queue lengths, and `make dead-letters` lists failed messages.
