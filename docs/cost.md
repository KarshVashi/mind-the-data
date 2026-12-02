# Cost

**November 2026, the first full month (M7).** All figures are AWS Cost Explorer, unblended, in USD, read on 2026-12-02 for 1 to 30 November. The `project` cost allocation tag is active, so the tagged figure is shown beside the account total; it only starts on 8 November (see Caveats). The partial-month analysis written on 14 November is kept below as history.

## Summary

| | USD |
| --- | --- |
| Account total, November, with VAT | 5.88 |
| Account total, before VAT (Tax 0.98) | 4.90 |
| of which tagged `project = mind-the-data` | 4.50 |
| AWS Budget (H5): £5, set as | 6.50 |
| Total with VAT as a share of the budget | 90% |
| PLAN 11 estimate, £1.50 to £3.50, at the budget's 1.30 USD per £ | about 1.95 to 4.55 |

**The month stayed inside the H5 budget but above the plan's estimate.** The total with VAT is 5.88 USD against 6.50. If the budget counts tax, its 80% alert (5.20) would have fired once VAT posted. Before VAT the account is 4.90 and the tagged spend 4.50, at or just over the top of the estimate. The 14 November projection was about 1.80 USD before VAT, from a steady day of 0.057 USD; the real month averaged about 0.15 USD a tagged day. S3 requests and Athena scans account for the gap.

December will not be lower by itself: the every-station feed (M8) and its station models run for the whole month and storage keeps growing. These are Cost Explorer figures, not a breakdown of causes. What drove the S3 and Athena lines beyond the 14 November projection has not been split into pipeline and dev work for the second half of the month; the workgroup split further down covers 1 to 13 November only. Whether to cut cost is the owner's call.

## By service, 1 to 30 November

| Service | USD | Note |
| --- | --- | --- |
| Amazon S3 | 3.407 | requests and storage (below); 3.135 tagged |
| Amazon Athena | 1.377 | 1.366 tagged |
| Tax | 0.980 | VAT |
| AWS Cost Explorer | 0.100 | the API calls behind these reports |
| Amazon ECR | 0.016 | not this project (untagged, no ECR in `infra/`) |
| AmazonCloudWatch | 0.000 | under a tenth of a cent |
| AWS Lambda, Glue, KMS, SNS, SQS, EventBridge | 0.000 | inside the free tier |
| **Total** | **5.880** | |

By usage type, tagged `project = mind-the-data` (4.50 USD of the total):

| Usage type | Quantity | USD |
| --- | --- | --- |
| S3 PUT, COPY, POST, LIST (Tier 1) | 354,080 requests | 1.876 |
| S3 GET and other reads (Tier 2) | 2,508,985 requests | 1.054 |
| Athena data scanned | 0.273 TB | 1.366 |
| S3 storage | 8.17 GB-month | 0.196 |
| Data transfer out | 0.27 GB | 0.005 |

Against the plan: PUTs at 354,000 are 2.5 times the 140,000 in PLAN 11 (the poller writes about five objects a minute, and from the M8 deploy a sixth feed); reads average about 83,000 a day against 31,000 on the 14 November steady day; Athena at 273 GB is 4.5 to 9 times the 30 to 60 GB assumed. Storage is on plan.

## History: partial month, 1 to 13 November

The text below is the 14 November partial-month report, unchanged except for its headings. Its projection (about 1.80 USD a month before VAT) was too low; see the summary above.

### Steady state

From 10 November the collector, the daily transform and the ops checks ran with little dev work. A tagged day then costs:

| Item | Per day | USD per day | Per 30 days |
| --- | --- | --- | --- |
| S3 PUT (Tier 1) | 7,189 requests | 0.038 | 1.15 |
| S3 GET (Tier 2) | ~31,000 requests | 0.013 | 0.39 |
| Athena | 1.1 GB scanned | 0.0056 | 0.17 |
| S3 storage | ~4 GB stored, growing | 0.003 | ~0.10 |
| **Total** | | **0.057** | **~1.80** |

**What drives it.** S3 PUT requests are two thirds of the bill. The poller writes about five objects a minute (one per feed per poll, ADR-003), about 216,000 a month, against the plan's estimate of 140,000 (PLAN 11). They cost about 1.15 USD a month and do not grow. Storage grows by about 0.2 GB a day and is the only line that rises month on month; it reaches the plan's figure of about £1.50 a month after a year. Athena in prod is pennies: staging reads two days of raw a run.

### Every station (M8, ADR-016)

From the M8 deploy, the collector also reads `Line/{id}/Arrivals` for every line each minute. That adds one object a minute and about 20 calls a minute. Estimated from the 50-station feed (about 51 KB gzipped a minute at 08:00 on 16 November):

| Item | Added per 30 days | USD per 30 days |
| --- | --- | --- |
| S3 PUT (Tier 1) | ~43,000 requests | ~0.23 |
| S3 storage | ~10 GB more each month | ~0.25 for each month kept |
| Athena (two staging models each read the feed's lookback window, ~0.36 GB gzipped a day) | ~65 GB scanned | ~0.33 |
| Lambda (poller at 1024 MB, ~216,000 GB-s), Glue | inside the free tier | 0 |

That is about $0.80 a month more at first, rising by about $0.25 for each month of data kept, before Intelligent-Tiering lowers older objects. November (the first full month after the deploy) is in the summary above: the request and Athena lines came in higher than this estimate plus the earlier projection.

### Dev Athena scans inflate the partial month

The first two weeks included the week-one review, the M4 gate rechecks and dbt runs against the dev database, all through the dev workgroup. Athena's per-workgroup metrics for 1 to 13 November (CloudWatch `AWS/Athena ProcessedBytes`, successful queries):

| Workgroup | GB processed |
| --- | --- |
| `mind-the-data-dev` | 16.9 |
| `mind-the-data-prod` | 6.7 |

So about 72% of the scans the workgroups recorded came from dev work. The dev queries also read raw objects directly, which shows up as S3 GET requests: 241,858 on 8 November and 190,384 on 9 November, against about 31,000 on a quiet day. 8 and 9 November together cost 0.53 USD, 40% of the period. The steady-state rows above leave those days out; a month of heavy analysis would cost more, not the pipeline.

## Caveats

- The `project` cost allocation tag shows from 8 November only. From 4 to 7 November the collector's S3 costs are in the untagged figure.
- The account holds another project's resources (ECR, the `wiki-lake-dev` workgroup). They are small and untagged, and are left out of the tagged figures.
- GitHub Actions and Cloudflare are free at this size and not in Cost Explorer.

## Re-running

Read-only, with the dev profile. Cost Explorer is a global service and answers in `us-east-1`. The end date is exclusive.

```sh
export AWS_PROFILE=mtd-dev
# By service:
aws ce get-cost-and-usage --region us-east-1 \
  --time-period Start=2026-11-01,End=2026-12-01 --granularity MONTHLY \
  --metrics UnblendedCost --group-by Type=DIMENSION,Key=SERVICE
# The project's tagged spend by usage type, per day:
aws ce get-cost-and-usage --region us-east-1 \
  --time-period Start=2026-11-01,End=2026-12-01 --granularity DAILY \
  --metrics UnblendedCost UsageQuantity --group-by Type=DIMENSION,Key=USAGE_TYPE \
  --filter '{"Tags":{"Key":"project","Values":["mind-the-data"]}}'
```

The workgroup split comes from CloudWatch (`aws cloudwatch get-metric-data` with the search expression `SEARCH('{AWS/Athena,QueryState,QueryType,WorkGroup} MetricName="ProcessedBytes"', 'Sum', 86400)` in `eu-west-2`).
