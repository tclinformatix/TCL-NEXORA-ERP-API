"""
Reconciliation reporting.

Every module answers the same question at the end of a run: how many rows were
in the source, how many landed in the target, and — for the difference — why.
"""
from collections import Counter

from ..models import MigrationIssue, MigrationRun


def summarise_run(run: MigrationRun) -> dict:
    issues = MigrationIssue.objects.filter(run=run)
    by_reason = Counter(issues.values_list('reason', flat=True))
    by_severity = Counter(issues.values_list('severity', flat=True))
    return {
        'module': run.module,
        'mode': run.mode,
        'status': run.status,
        'started_at': run.started_at,
        'duration_seconds': run.duration_seconds,
        'stats': run.stats or {},
        'issue_counts_by_severity': dict(by_severity),
        'issue_counts_by_reason': dict(by_reason.most_common()),
    }


def render_run(run: MigrationRun, *, max_reasons: int = 20) -> str:
    data = summarise_run(run)
    stats = data['stats']
    lines = [
        "=" * 72,
        f"  {data['module']}  [{data['mode']}]  {data['status']}",
        "=" * 72,
    ]
    if data['duration_seconds'] is not None:
        lines.append(f"  duration        : {data['duration_seconds']:.1f}s")

    ordered = ['source_rows', 'created', 'updated', 'unchanged', 'skipped', 'failed']
    for key in ordered:
        if key in stats:
            lines.append(f"  {key:<16}: {stats[key]}")
    for key in sorted(k for k in stats if k not in ordered):
        lines.append(f"  {key:<16}: {stats[key]}")

    accounted = sum(stats.get(k, 0) for k in
                    ('created', 'updated', 'unchanged', 'skipped', 'failed'))
    source = stats.get('source_rows')
    if source is not None and accounted != source:
        lines.append(
            f"  !! UNACCOUNTED  : {source - accounted} rows neither migrated nor "
            "explained — investigate before trusting this run"
        )

    reasons = data['issue_counts_by_reason']
    if reasons:
        lines.append("  reasons:")
        for reason, count in list(reasons.items())[:max_reasons]:
            lines.append(f"    {count:>6}  {reason}")
        if len(reasons) > max_reasons:
            lines.append(f"    ... and {len(reasons) - max_reasons} more")
    return "\n".join(lines)


def render_latest(module: str | None = None, limit: int = 10) -> str:
    qs = MigrationRun.objects.all()
    if module:
        qs = qs.filter(module=module)
    runs = list(qs.order_by('-started_at')[:limit])
    if not runs:
        return "No migration runs recorded."
    return "\n\n".join(render_run(r) for r in runs)
