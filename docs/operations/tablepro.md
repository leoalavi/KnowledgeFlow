# TablePro

TablePro can browse the jobs table in DynamoDB Local. These steps follow the TablePro documentation for version 0.92.

> **Verified** on 25 December 2026 with TablePro 0.92.1 and its DynamoDB driver 0.92.1: installing the driver, connecting with the values below, the table in the sidebar, and both queries. The row counts matched direct requests to the database. **Not verified:** opening the table with a click, editing, and the Query or Scan label.

## Connect

1. Start the database with `make up`.
2. In TablePro, create a connection and choose **DynamoDB**. The first time, click **Install and Continue** to install the driver. It is a separate download, signed by the developer of TablePro.
3. Fill in the form:

| Field | Value |
| --- | --- |
| Name | `KnowledgeFlow local` |
| Auth Method | **DynamoDB Local (no credentials)** |
| AWS Region | `ap-southeast-2` |
| Custom Endpoint | Leave empty. If you changed `KF_PORT_DYNAMODB`, enter `http://localhost:<port>`. |

4. Click **Test Connection**, then **Connect**, and open `knowledgeflow-local-jobs`. It has rows after you run `make demo`.

Do not choose **AWS Profile** for this connection. That would use your real AWS credentials.

## Useful queries

Everything stored for one client. Besides jobs, this includes idempotency records and request counters:

```sql
SELECT * FROM "knowledgeflow-local-jobs" WHERE "PK" = 'CLIENT#client-alpha'
```

Only the jobs, newest first, with the key condition that the API uses:

```json
Query {
  "TableName": "knowledgeflow-local-jobs",
  "KeyConditionExpression": "PK = :pk AND begins_with(SK, :job)",
  "ExpressionAttributeValues": { ":pk": { "S": "CLIENT#client-alpha" }, ":job": { "S": "JOB#" } },
  "ScanIndexForward": false,
  "Limit": 5
}
```

`Limit` does not shorten the list here. In DynamoDB it is the size of one page, and TablePro went on to the next page: with six jobs, it showed all six.

## Good to know

- According to its documentation, TablePro shows in the status bar whether a request was a **Query** or a **Scan**. On AWS, a scan is charged for the whole table.
- Edits skip the state machine. Changing `status` by hand can create a job that the application would never produce.
- The data is kept in the volume `knowledgeflow_dynamodb`. Items with `entity` set to `rate` are request counters.
- Local passwords do not exist. DynamoDB Local accepts any credentials whose access key has only letters and digits.
- S3 objects and queue messages are not in DynamoDB. `make metrics` shows the queue lengths, and `make dead-letters` lists failed messages.
