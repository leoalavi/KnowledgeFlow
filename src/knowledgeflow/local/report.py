"""Summarise the metrics in local JSON logs.

docker compose logs --no-color --no-log-prefix api worker | python -m knowledgeflow.local.report
"""

import json
import sys
from collections import defaultdict
from collections.abc import Iterable
from statistics import quantiles

from knowledgeflow.adapters.clients import sqs_client
from knowledgeflow.config import Settings, get_settings

_DISTRIBUTIONS = ("Ms", "Bytes")


def summarise(lines: Iterable[str]) -> list[str]:
    values: dict[str, list[float]] = defaultdict(list)
    failures: dict[str, int] = defaultdict(int)
    for line in lines:
        try:
            entry = json.loads(line)
            directives = entry["_aws"]["CloudWatchMetrics"]
        except ValueError, KeyError, TypeError:
            continue
        for directive in directives:
            for metric in directive["Metrics"]:
                values[f"{entry['Service']}/{metric['Name']}"].append(entry[metric["Name"]])
        if "FailureCode" in entry:
            failures[entry["FailureCode"]] += 1
    report = []
    for name, series in sorted(values.items()):
        if name.endswith(_DISTRIBUTIONS):
            report.append(
                f"{name:<28} n={len(series):<6} p50={percentile(series, 50):<10.1f} "
                f"p95={percentile(series, 95):<10.1f} max={max(series):.1f}"
            )
        else:
            report.append(f"{name:<28} total={sum(series):g}")
    report += [f"{'failure ' + code:<28} total={count}" for code, count in sorted(failures.items())]
    return report


def percentile(values: list[float], rank: int) -> float:
    if len(values) == 1:
        return values[0]
    return quantiles(values, n=100, method="inclusive")[rank - 1]


def queue_depths(settings: Settings) -> list[str]:
    client = sqs_client(settings)
    lines = []
    for name in (settings.processing_queue, settings.dead_letter_queue):
        attributes = client.get_queue_attributes(
            QueueUrl=client.get_queue_url(QueueName=name)["QueueUrl"],
            AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
        )["Attributes"]
        waiting = attributes["ApproximateNumberOfMessages"]
        hidden = attributes["ApproximateNumberOfMessagesNotVisible"]
        lines.append(f"{name:<40} waiting={waiting} in_flight={hidden}")
    return lines


def main() -> None:
    lines = [*summarise(sys.stdin), "", *queue_depths(get_settings())]
    sys.stdout.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
