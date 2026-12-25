# AWS learning roadmap 2027

This is a plan for you, Leo, to put KnowledgeFlow on AWS yourself. It contains tasks, questions and acceptance criteria. It deliberately contains no Terraform, no IAM policies and no finished commands.

**How to use it.** Work through the milestones in order. Before each exercise, write down what you expect. Then do it, and compare. A wrong prediction that you can explain is worth more than a correct result that you cannot.

**What already exists:** the application, Lambda entry points for the API and the worker, metrics in a CloudWatch format, and settings that refuse to mix local and AWS configuration.
**What you will build:** everything in AWS.

Links and exam facts were checked on 25 December 2026. AWS changes, so check them again.

## Contents

| Milestone | Result |
| --- | --- |
| [0. A safe account](#milestone-0-a-safe-account) | An account that cannot surprise you |
| [1. Terraform foundations](#milestone-1-terraform-foundations) | Remote state and an empty, reviewed stack |
| [2. Storage and database](#milestone-2-storage-and-database) | Private buckets and the jobs table |
| [3. Queues and events](#milestone-3-queues-and-events) | An upload puts a message on the queue |
| [4. The worker on Lambda](#milestone-4-the-worker-on-lambda) | A document is processed in AWS |
| [5. The API](#milestone-5-the-api) | The example client works against AWS |
| [6. Observability](#milestone-6-observability) | You notice a failure before a client does |
| [7. Delivery](#milestone-7-delivery) | GitHub Actions deploys without stored keys |
| [8. Proof and teardown](#milestone-8-proof-and-teardown) | Measurements, failure drills, an empty account |

## Target architecture

```mermaid
flowchart LR
    C[Client service] -->|HTTPS| G[API Gateway<br/>HTTP API, throttling]
    G --> LA[Lambda: API<br/>aws.api.handler]
    LA --> DB[(DynamoDB<br/>jobs)]
    LA -.->|signs links| C
    C -->|presigned POST| SD[(S3 documents<br/>versioned, private)]
    SD -->|ObjectCreated| Q[[SQS processing]]
    LA -->|retry message| Q
    Q -->|event source mapping<br/>partial batch responses| LW[Lambda: worker<br/>aws.worker.handler]
    LW --> DB
    LW --> SD
    LW --> SR[(S3 results<br/>private)]
    C -->|presigned GET| SR
    Q -.->|after 4 deliveries| DLQ[[SQS dead letters]]
    LA & LW -->|logs and metrics| CW[CloudWatch]
    DLQ -.->|alarm| CW
    CW --> N[SNS: e-mail to you]
```

Delivery, without any long-lived AWS key:

```mermaid
flowchart LR
    PR[Pull request] --> CI[CI: tests, audit]
    CI --> P[terraform plan<br/>read-only role]
    P --> R{You review}
    R -->|merge, approve| D[terraform apply<br/>deploy role]
    GH[GitHub OIDC token] -.->|short-lived credentials| P
    GH -.-> D
    D --> A[Alias moves to<br/>the new version]
    A -->|alarm| B[Roll back]
```

Who may do what. Turning this table into policies is your task:

| Identity | Needs | Must not be able to |
| --- | --- | --- |
| API function | Read and write jobs, sign uploads and result downloads, delete a client's objects, send retry messages | Consume the queue |
| Worker function | Consume the queue and change visibility, read and update jobs, read documents, delete document versions, write and delete results | Send messages, create jobs |
| S3 service | Send to the processing queue, from one bucket only | Send to any other queue |
| Deploy role | Manage this stack's resources, from one repository and branch only | Touch anything outside the stack |
| You | Administer, with short-lived credentials and MFA | Use a permanent access key |

Decide for yourself why each of these rights is needed by finding the call in the code.

## Rules for every milestone

- **Ask what it costs first.** Look up the price and the free allowance before creating a resource type.
- **Everything through Terraform.** The console is for looking. A resource created by hand is a bug.
- **Synthetic documents only.** Never use real student, university or employer data.
- **Destroy at the end of a session** until milestone 7, unless a task needs something to keep running.
- **Never put a secret in Git, in a variable default or in an output.**
- **Keep a diary**: prediction, result, surprise. It becomes your case study and your interview preparation.

---

## Milestone 0: A safe account

**Goal:** an account where a mistake is small and visible.

**Tasks**

1. Create the account. Protect the root user with MFA, make sure that it has no access keys, and stop using it.
2. Set up daily access through IAM Identity Center with short-lived credentials.
3. Create a monthly budget with several alert thresholds, on actual and on forecast cost.
4. Choose the region and write down why. Consider latency, price, and where documents may be stored.
5. Confirm that CloudTrail records your own actions.

**Read:** [IAM best practices](https://docs.aws.amazon.com/IAM/latest/UserGuide/best-practices.html) · [Identity Center: first administrator](https://docs.aws.amazon.com/singlesignon/latest/userguide/get-started-assign-account-access-admin-user.html) · [Managing costs with budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html) · [CloudTrail](https://docs.aws.amazon.com/awscloudtrail/latest/userguide/cloudtrail-user-guide.html) · [Free Tier](https://aws.amazon.com/free/)

| Exercise | Expected outcome |
| --- | --- |
| Find your own sign-in in CloudTrail | You can name the event, the identity and the source address |
| Let your credentials expire, then call AWS | You recognise the error and renew them without creating a key |
| Explain why a budget alert is not a spending limit | You know how late cost data can be, and what could be spent meanwhile |

**Done when**

- [ ] Root has MFA and no access keys
- [ ] `aws sts get-caller-identity` shows an assumed role, not a user
- [ ] A budget alert has reached your inbox at least once (use a very low threshold)

**Interview questions:** What is the difference between a user, a role and a session? What can the root user do that an administrator cannot? What is the first thing you do in a new account, and why?

---

## Milestone 1: Terraform foundations

**Goal:** a repeatable way to create and destroy everything.

**Infrastructure-as-code requirements** (valid for all later milestones)

| Requirement | Reason to discover |
| --- | --- |
| Pinned Terraform and provider versions, with the lock file committed | What happens to a colleague without it? |
| Remote state: encrypted, versioned, locked, private | What does the state contain? |
| Modules with one responsibility and typed, validated variables | When is a module too small? |
| Separate state for each environment | What would a shared state risk? |
| The same tags on every resource | How else would you find the cost of this project? |
| No hard-coded account identifiers or resource addresses | |
| Deletion protection where data would be lost | Which resources here hold data that cannot be recreated? |
| Formatting, validation and a security scanner in CI | |

**Tasks**

1. Design the directory layout under `infra/` and record it as an ADR.
2. Solve the chicken-and-egg problem: the state needs a bucket, and the bucket should be managed. Choose an approach and justify it.
3. Create a stack that contains only tags and one harmless resource. Plan, apply, change, destroy.
4. Write a first `terraform test`.

**Read:** [S3 backend](https://developer.hashicorp.com/terraform/language/backend/s3) · [Tests](https://developer.hashicorp.com/terraform/language/tests) · [AWS provider](https://registry.terraform.io/providers/hashicorp/aws/latest/docs)

| Exercise | Expected outcome |
| --- | --- |
| Change a tag in the console, then plan | You can explain drift and choose how to resolve it |
| Run two applies at once | One is refused, and you know what refused it |
| Open the state file | You find at least one value that you would not publish |
| Rename a resource in the code | You predict destroy and create, then avoid it |

**Done when**

- [ ] `apply`, `plan` (no changes) and `destroy` work from a clean checkout
- [ ] The state is not in Git, and an outsider cannot read it
- [ ] You can explain a plan line by line, including "known after apply"

**Interview questions:** What is state for? Why not keep it in Git? What do you do when an apply fails halfway? When would you choose AWS SAM or CloudFormation instead?

---

## Milestone 2: Storage and database

**Goal:** the resources that hold data, private by default.

**Tasks**

1. Create the jobs table. Derive its keys, capacity mode and TTL attribute from [ARCHITECTURE.md](ARCHITECTURE.md). [provision.py](src/knowledgeflow/local/provision.py) shows what local development uses. List what it leaves out.
2. Create the two buckets. Decide on versioning, encryption, public access and transport security for each of them.
3. Write lifecycle rules for: old document versions, results that no job refers to, and unfinished multipart uploads.
4. Decide how long documents should be kept, and what deletion must guarantee.
5. Decide on point-in-time recovery. What does it protect that versioning does not? How does it interact with a promise to delete?

**Read:** [DynamoDB TTL](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/TTL.html) · [Condition expressions](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Expressions.ConditionExpressions.html) · [Point-in-time recovery](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/PointInTimeRecovery.html) · [Block public access](https://docs.aws.amazon.com/AmazonS3/latest/userguide/access-control-block-public-access.html) · [Lifecycle](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lifecycle-mgmt.html) · [KMS](https://docs.aws.amazon.com/kms/latest/developerguide/overview.html)

| Exercise | Expected outcome |
| --- | --- |
| Try to make one object public | It is refused, and you can say which layer refused it |
| Request an object over plain HTTP | Refused because of your policy |
| Upload the same key twice, delete it, then restore it | You can explain a delete marker |
| Compare SSE-S3 with a customer managed KMS key | A table of cost, control, audit trail and extra permissions, and a decision |
| Run one query and one scan in TablePro | You can predict the consumed capacity of both |

**Done when**

- [ ] A script that you wrote shows that both buckets refuse anonymous access
- [ ] The repository class of the application can create, read and list a job in the real table
- [ ] An ADR records retention, encryption and recovery

**Interview questions:** Why one table? How would you add "all failed jobs"? What is a hot partition, and could a client cause one here? Is a TTL deletion exact?

---

## Milestone 3: Queues and events

**Goal:** an upload reaches the queue without any code of yours.

**Tasks**

1. Create the processing queue and the dead-letter queue with a redrive policy.
2. Allow S3 to send to the queue. Restrict the permission to your bucket *and* your account, and find out what the "confused deputy" problem is.
3. Configure the bucket notification for the `uploads/` prefix.
4. Choose the visibility timeout. Start from the AWS recommendation for Lambda and the order of timeouts in [ARCHITECTURE.md](ARCHITECTURE.md).
5. Choose retention for both queues. Which should keep messages longer, and why?

**Read:** [S3 event notifications](https://docs.aws.amazon.com/AmazonS3/latest/userguide/EventNotifications.html) · [Permissions for S3 to send events](https://docs.aws.amazon.com/AmazonS3/latest/userguide/grant-destinations-permissions-to-s3.html) · [Dead-letter queues](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html) · [Visibility timeout](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-visibility-timeout.html)

| Exercise | Expected outcome |
| --- | --- |
| Look at the queue right after creating the notification | You find a message that no upload caused, and the line of code that ignores it |
| Compare a real S3 event with the output of [event_bridge.py](src/knowledgeflow/local/event_bridge.py) | A list of differences, and proof that the worker's parser accepts the real one |
| Remove the source condition from the queue policy | You can describe who could now send messages |
| Receive a message several times without deleting it | It moves to the dead-letter queue when you predicted |

**Done when**

- [ ] An upload through a presigned form puts exactly one message on the queue
- [ ] An upload outside the prefix puts none there
- [ ] Real measurements of the notification delay for 20 uploads are in your diary

**Interview questions:** Standard or FIFO, and why? What happens to a message that is processed for longer than its visibility timeout? Why not let S3 call Lambda directly?

---

## Milestone 4: The worker on Lambda

**Goal:** the hardest milestone. A document is processed by your function, with a role that can do nothing else.

**Tasks**

1. Package the worker. Compare a zip archive with a container image, for arm64. The entry point is `knowledgeflow.aws.worker.handler`. The worker needs neither FastAPI nor Mangum.
2. Write the worker's role by hand from the calls in `adapters/`. Do not start from a managed policy.
3. Set timeout, memory and temporary storage. The parser process needs memory *in addition to* the worker. Check [configuration.md](docs/operations/configuration.md), and keep the order of timeouts valid.
4. Connect the queue. Read the comment at the top of [worker.py](src/knowledgeflow/aws/worker.py) before you do, and find out what happens if you ignore it.
5. Choose batch size and maximum concurrency. Which limit protects DynamoDB, and which protects your budget?
6. Decide where the function runs. Does it need a VPC? What would that cost?

**Read:** [Python packages](https://docs.aws.amazon.com/lambda/latest/dg/python-package.html) · [Python images](https://docs.aws.amazon.com/lambda/latest/dg/python-image.html) · [Configuring SQS as a source](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-configure.html) · [Error handling with SQS](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-errorhandling.html) · [Concurrency](https://docs.aws.amazon.com/lambda/latest/dg/lambda-concurrency.html) · [Quotas](https://docs.aws.amazon.com/lambda/latest/dg/gettingstarted-limits.html) · [Policy validation](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-analyzer-policy-validation.html)

**Security and IAM exercises**

| Exercise | Expected outcome |
| --- | --- |
| Remove one permission at a time and process a document | For each one: predicted error, actual error, and how the client sees it |
| Try to read a job with the worker's role that it should not need to read | You find out whether your policy can separate clients, and why that is the application's job here |
| Find every `*` in your policy | Each is justified in writing or removed |
| Print the variable *names* that the PDF child process sees on Lambda | No credentials. Then explain why this is still not a sandbox. |
| Remove the permission to change message visibility | You predict what happens to temporary errors before trying it |

**Other exercises**

| Exercise | Expected outcome |
| --- | --- |
| Process the same document with four memory sizes | A table of duration and cost, and a reasoned choice |
| Send a batch of ten messages with one malformed | Nine succeed, and only one returns |
| Turn partial batch responses off and repeat it | You can explain exactly which messages are lost or repeated |

**Done when**

- [ ] Both sample documents complete in AWS
- [ ] The policy names exact resources and passes validation without findings
- [ ] An encrypted PDF fails at once, and a malformed message reaches the dead-letter queue

**Interview questions:** What is a cold start, and what is slow in ours? Reserved or provisioned concurrency? How does Lambda scale on a queue? What are the limits of a Lambda function, and when would you move this worker to a container?

---

## Milestone 5: The API

**Goal:** the example client works against AWS with only its address and key changed.

**Tasks**

1. Deploy `knowledgeflow.aws.api.handler` behind an API Gateway HTTP API. Compare HTTP and REST APIs first, and write down which features you give up.
2. Write the API function's role. Remember that a presigned link can do no more than the role that signed it.
3. Configure throttling. Which attacks does it stop that the limits in the application do not?
4. Decide which routes are public. [SECURITY.md](SECURITY.md) names one that should not be.
5. Store the client keys. Compare environment variables, Parameter Store and Secrets Manager by cost, rotation and size limits. The application reads `KF_API_KEYS`, so decide how the value gets there.
6. Design stronger authentication as an ADR: IAM authorisation, or JWT with an identity provider. Implementing it is optional.

**Read:** [HTTP or REST API](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-vs-rest.html) · [Lambda integration](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-develop-integrations-lambda.html) · [Throttling](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-throttling.html) · [Parameter Store](https://docs.aws.amazon.com/systems-manager/latest/userguide/systems-manager-parameter-store.html) · [CORS for S3](https://docs.aws.amazon.com/AmazonS3/latest/userguide/cors.html)

| Exercise | Expected outcome |
| --- | --- |
| Break the upload policy in the five ways that the integration tests use | The real S3 refuses all of them. Note differences in the error codes. |
| Use a presigned link after the function's credentials expired | You can explain why a link may end before its stated time |
| Measure 20 cold and 200 warm requests | p50 and p95 of both, and a decision about Mangum recorded in [ADR 0002](docs/adr/0002-fastapi-and-lambda-adapter.md) |
| Rotate a key while a client sends requests | No failed request |
| Upload from a browser page | It fails first. You explain why, and decide whether to allow it. |

**Done when**

- [ ] `examples/sylla_ingestion.py` succeeds against AWS
- [ ] One client cannot read another's job in AWS
- [ ] Throttling answers 429, and the example client recovers from it
- [ ] No secret is visible in the Terraform plan output or in Git

**Interview questions:** Why does the file not pass through the API? How does a presigned link work without a call to AWS? Authentication or authorisation: where does each happen here? 401, 403 or 404 for someone else's job?

---

## Milestone 6: Observability

**Goal:** you know about a problem before a client tells you.

**Tasks**

1. Confirm that CloudWatch extracts the metrics from the log lines. This has never been tested. If it does not work, find out why.
2. Set log retention. What is the default, and what does it cost in the long run?
3. Build a dashboard that answers, in this order: Are clients affected? Where? Since when?
4. Create alarms with a notification: dead letters, age of the oldest message, server errors, failure rate, worker errors, throttling.
5. Write a runbook for each alarm: what it means, what to check first, and how to recover.
6. Decide whether you need tracing now. [ADR 0009](docs/adr/0009-metrics-in-logs.md) says not yet. Try X-Ray and see whether you agree.

**Read:** [Embedded metric format](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch_Embedded_Metric_Format_Specification.html) · [Alarms](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/AlarmThatSendsEmail.html) · [Logs Insights syntax](https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/CWL_QuerySyntax.html) · [API Gateway access logs](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-logging.html) · [Lambda and X-Ray](https://docs.aws.amazon.com/xray/latest/devguide/xray-services-lambda.html)

**Troubleshooting drills.** Break it on purpose, then diagnose it using *only* CloudWatch:

| Drill | You must find |
| --- | --- |
| Set the worker's memory too low | The limit that ended it, and how the job appears to the client |
| Set the function timeout below the parser timeout | Why the job is only recovered after the lease |
| Take away the right to write results | The first log line that names the cause |
| Set maximum concurrency to its minimum and send 200 documents | The metric that shows waiting clients |
| Send a message that is not JSON | The path from alarm to message to decision |
| Follow one document from request to result | One query that shows both functions, by correlation identifier |

**Done when**

- [ ] Every alarm has fired once in a drill and has been resolved with its runbook
- [ ] You can state the cost of your custom metrics
- [ ] A search of all log groups finds no filename, document text or link

**Interview questions:** Why alarm on age, not on length? What is a good alarm? Metric, log or trace: when which? How would you define a service level objective for this system?

---

## Milestone 7: Delivery

**Goal:** a reviewed change reaches AWS without anybody's keys.

**Tasks**

1. Connect GitHub to AWS with OpenID Connect. Restrict the trust to this repository, and separate planning from applying.
2. Show the plan in the pull request. Apply only after a manual approval.
3. Publish versions and move an alias. Decide what is shifted gradually, and what triggers a rollback.
4. Run a smoke test after deployment, and make it able to stop the release.
5. Use separate environments. What differs between them, and what must not?

**Read:** [GitHub OIDC with AWS](https://docs.github.com/en/actions/security-for-github-actions/security-hardening-your-deployments/configuring-openid-connect-in-amazon-web-services) · [OIDC providers in IAM](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_providers_create_oidc.html) · [Versions](https://docs.aws.amazon.com/lambda/latest/dg/configuration-versions.html) · [Aliases](https://docs.aws.amazon.com/lambda/latest/dg/configuration-aliases.html) · [CodeDeploy for Lambda](https://docs.aws.amazon.com/codedeploy/latest/userguide/deployment-steps-lambda.html)

| Exercise | Expected outcome |
| --- | --- |
| Try to assume the deploy role from another branch | Refused. You can point to the condition that did it. |
| Deploy a version that fails its smoke test | Clients keep using the old version |
| Release a worker that cannot read messages of the old version | You understand compatibility while both versions run, and describe a safe order |
| Rebuild the same commit twice | You explain any difference between the packages |

**Done when**

- [ ] No AWS key exists in GitHub
- [ ] A rollback takes less than five minutes, measured
- [ ] The apply role cannot be used by a pull request from a fork

**Interview questions:** Why OIDC and not an access key? Blue/green, canary or rolling? How do you change a database or message format without downtime?

---

## Milestone 8: Proof and teardown

**Goal:** real numbers, honest limits and an empty account.

**Tasks**

1. Repeat the load test with synthetic documents against AWS. Set a spending limit for the experiment first. Keep the results separate from the local ones in [performance.md](docs/performance.md).
2. Repeat the failure drills: duplicate messages, an error during publishing, a full dead-letter queue and its replay.
3. Compare the bill with your estimate, and explain the largest difference.
4. Update the threat model in [SECURITY.md](SECURITY.md) with what you verified on AWS.
5. Write the case study.
6. Tear everything down, and prove it.

### Cost management

Estimate **before** milestone 2, and correct the estimate after each milestone. Use the [pricing calculator](https://calculator.aws/) and the [Lambda pricing page](https://aws.amazon.com/lambda/pricing/). This table lists what to look up. It gives no prices, because they change.

| Service | You pay for | Cost while idle | Your lever |
| --- | --- | --- | --- |
| Lambda | Requests, duration × memory | None, unless provisioned concurrency is on | Memory, timeout, maximum concurrency |
| API Gateway | Requests | None | Throttling, polling interval of clients |
| S3 | Storage, requests, data out | Storage | Lifecycle rules, old versions |
| SQS | Requests, including empty polls by the event source mapping | Small | Batch size and window |
| DynamoDB | Reads, writes, storage. One write per request goes to the rate limit. | Storage, recovery if enabled | Item size, on-demand limits |
| CloudWatch | Log volume, custom metrics, alarms, dashboards | Alarms, dashboards, stored logs | Retention, few dimensions |
| KMS, Secrets Manager | Keys or secrets per month, requests | Yes | Only if the ADR justifies them |

Calculate three cases: 100, 10,000 and 1,000,000 documents a month. State the document size, the number of polls per job, the log volume per document and the retention. Then find out which assumption changes the total most.

Do not add NAT gateways, RDS, ECS services, managed Redis or Kubernetes. Several of them cost money every hour, and nothing here needs them.

### Teardown requirements

- [ ] The order is documented: which resources refuse deletion while they contain data?
- [ ] `terraform destroy` succeeds, including versioned buckets, and you thought about what it erases
- [ ] The state bucket and the log groups that Lambda created by itself are handled as well
- [ ] A search by tag finds nothing in the region
- [ ] The bill is checked again after two days and at the end of the month
- [ ] The stack can be created again from an empty account by following your own document

**Interview questions:** What does one document cost, and what dominates? What breaks first at 100 times the load? What would you do differently? Which guarantee does the system *not* give?

---

## Mapping to the exam

**AWS Certified Developer – Associate (DVA-C03)**, from the [official exam guide](https://docs.aws.amazon.com/aws-certification/latest/developer-associate-03/developer-associate-03.html). Registration opened on 27 October 2026. The last day for the previous version, DVA-C02, was 30 November 2026, so older courses may not match.

| Domain and task | Milestones | Study separately |
| --- | --- | --- |
| **1. Development with AWS Services (30%)** | | |
| 1.1 Applications hosted on AWS | 3, 4, 5 | EventBridge, SNS, Step Functions, streaming, managed AI services |
| 1.2 Code for Lambda | 4 | Access to a VPC, layers, destinations |
| 1.3 Data stores | 2 | Secondary indexes in practice, ElastiCache, RDS |
| **2. Security (26%)** | | |
| 2.1 Authentication and authorisation | 0, 4, 5, 7 | Cognito, federation |
| 2.2 Encryption and sensitive data | 2, 5 | Certificates, client-side encryption, key rotation |
| 2.3 Risks of AI services | None. KnowledgeFlow calls no model. | Guardrails, prompt injection, private access to models, safe logging. Study it with Sylla in mind. |
| **3. Testing and Deployment (22%)** | | |
| 3.1 Application artifacts | 4, 5 | ECR, AppConfig |
| 3.2 Testing in AWS | 5, 8 | [AWS SAM](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/what-is-sam.html), mock integrations |
| 3.3 CI/CD services | 7 (with GitHub Actions) | [CodePipeline](https://docs.aws.amazon.com/codepipeline/latest/userguide/welcome.html), CodeDeploy, CloudFormation, ECS deployments |
| **4. Troubleshooting and Optimization (22%)** | | |
| 4.1 Root cause analysis | 6 | AWS AI tools for troubleshooting |
| 4.2 Logging, monitoring, observability | 6 | X-Ray in depth |
| 4.3 Optimisation | 4, 8 | DAX, CloudFront, caching |

Two warnings. This project uses Terraform and GitHub Actions, while the exam asks about the AWS tools. Rebuild one small part with AWS SAM and deploy it with CodePipeline to close that gap. And several skills mention AWS AI tools for development, which this project does not cover.

## Final acceptance

The roadmap is complete when you can do this without help:

- [ ] Draw the architecture from memory and explain every arrow and its failure
- [ ] Defend each permission of both functions
- [ ] Break something, and find it within ten minutes
- [ ] State measured latency, throughput and cost, and how you measured them
- [ ] Create the whole system from an empty account, and remove it again
