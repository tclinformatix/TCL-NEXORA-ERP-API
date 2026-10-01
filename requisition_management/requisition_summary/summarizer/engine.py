import logging
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field

from django.utils import timezone

from ..models import DailyRequisitionSummaryHeader, SummaryStatus
from .client import SummarizerUnavailable, make_client, summarizer_config
from .facts import build_header_facts
from .hardware import chunk_size_for, detect_placement, estimated_seconds
from .prompt import PROMPT_VERSION, build_messages
from .validator import assemble, check_phrase, clean_phrase, render_template, repair_phrase, tidy_phrase

logger = logging.getLogger(__name__)

CPU_REQUEST_TIMEOUT = 240
HEARTBEAT_SECONDS = 2
# A fallback line is already exact; re-asking the model for the same facts on every
# click would cost a full call (seconds on GPU, tens of seconds on CPU) to change wording.
REUSABLE_STATUSES = (SummaryStatus.SUCCESS, SummaryStatus.FALLBACK)


@dataclass
class RunReport:
    total: int = 0
    skipped: int = 0
    kept: int = 0
    done: int = 0
    fallback: int = 0
    failed: int = 0
    items: int = 0
    items_pending: int = 0
    items_done: int = 0
    mode: str = ""
    estimated_seconds: int = 0
    concurrency: int = 0
    llm_available: bool = True
    message: str = ""
    # header_id -> {"name", "state"}; state is queued | thinking | done | reused | kept | fallback | failed
    projects: dict = field(default_factory=dict)
    completed_ids: list = field(default_factory=list)
    started_at: float = field(default_factory=time.time)

    def mark(self, header_id, state):
        self.projects[header_id]["state"] = state
        if state in ("done", "reused", "kept", "fallback", "failed"):
            self.completed_ids.append(header_id)

    def as_dict(self):
        return {
            "total": self.total, "skipped": self.skipped, "kept": self.kept, "done": self.done,
            "fallback": self.fallback, "failed": self.failed,
            "items": self.items, "items_pending": self.items_pending, "items_done": self.items_done,
            "mode": self.mode, "concurrency": self.concurrency, "estimated_seconds": self.estimated_seconds,
            "llm_available": self.llm_available, "message": self.message,
            "projects": [{"id": pk, **info} for pk, info in self.projects.items()],
            "current": [info["name"] for info in self.projects.values() if info["state"] == "thinking"],
            "completed_ids": list(self.completed_ids),
            "elapsed": round(time.time() - self.started_at, 1),
        }


def _chunks(items, size):
    return [items[i:i + size] for i in range(0, len(items), size)] or [[]]


class SummaryEngine:
    """
    Generates top-sheet particulars for one date.

    Only the HTTP calls run on worker threads; the ORM is touched from the calling
    thread alone, so a run holds one database connection however many prompts are
    in flight.
    """

    def __init__(self, client=None, config=None):
        self.config = config or summarizer_config()
        self._owns_client = client is None
        self.client = client or make_client(self.config)

    def close(self):
        if self._owns_client:
            self.client.close()

    # -- one call's worth of items ------------------------------------------------

    def _phrase_chunk(self, facts):
        """Returns ({fact_id: phrase}, fallback_count). Never raises for bad model output."""
        phrases, problems = {}, {}
        hosted = getattr(self.client, "hosted", False)
        try:
            raw = self.client.phrase_items(build_messages(facts, hosted=hosted), len(facts))
        except SummarizerUnavailable:
            raise
        except Exception as exc:
            logger.warning(f"Summarizer call failed for {len(facts)} item(s): {exc}")
            raw = {}

        for fact in facts:
            phrase = clean_phrase(raw.get(fact.id, ""))
            issues = check_phrase(fact, phrase)
            repaired = repair_phrase(fact, phrase, issues)
            if not issues or repaired:
                phrases[fact.id] = repaired or phrase
            else:
                problems[fact.id] = issues

        if problems and raw:
            # One focused retry carrying only the rejected items and what was wrong, sampled
            # differently: the first attempt's settings would reproduce the same mistake.
            retry_facts = [f for f in facts if f.id in problems]
            try:
                retried = self.client.phrase_items(build_messages(retry_facts, corrections=problems, hosted=hosted), len(retry_facts), retry=True)
            except Exception as exc:
                logger.warning(f"Summarizer retry failed for {len(retry_facts)} item(s): {exc}")
                retried = {}
            for fact in retry_facts:
                phrase = clean_phrase(retried.get(fact.id, ""))
                issues = check_phrase(fact, phrase)
                repaired = repair_phrase(fact, phrase, issues)
                if not issues or repaired:
                    phrases[fact.id] = repaired or phrase
                    problems.pop(fact.id)

        for fact in facts:
            phrases[fact.id] = tidy_phrase(fact, phrases[fact.id]) if fact.id in phrases else render_template(fact)
        return phrases, len(problems)

    # -- the run --------------------------------------------------------------------

    def _save(self, header_id, particulars, status, fingerprint):
        DailyRequisitionSummaryHeader.objects.filter(pk=header_id).update(
            particulars=particulars,
            summary_status=status,
            summary_fingerprint=fingerprint,
            summarized_at=timezone.now(),
            is_summarized=True,
        )

    def run(self, date, force=False, header_ids=None, on_progress=None, deadline=None):
        report = RunReport()
        notify = on_progress or (lambda r: None)
        headers = build_header_facts(date, header_ids)
        # The client's own name for it: part of each fingerprint, so switching model or
        # provider regenerates summaries written by the previous one.
        model = getattr(self.client, "model", None) or self.config["MODEL"]
        report.total = len(headers)
        # A hand-edited summary survives every date-wide run, forced or not. Naming the
        # row (regenerating that one summary) is the only way to replace it.
        keep_manual = not header_ids

        pending = []
        for header in headers:
            report.items += len(header.items)
            report.projects[header.header_id] = {"name": header.project_name, "state": "queued"}
            fingerprint = header.fingerprint(PROMPT_VERSION, model)
            if not header.items:
                # Left behind when its last line was deleted: nothing to describe, and no
                # blank row on the top sheet. Re-checked in the delete so a line added
                # meanwhile keeps the header.
                DailyRequisitionSummaryHeader.objects.filter(pk=header.header_id).without_line_items().delete()
                report.total -= 1
                report.projects.pop(header.header_id, None)
            elif keep_manual and header.stored_status == SummaryStatus.MANUAL:
                DailyRequisitionSummaryHeader.objects.filter(pk=header.header_id, is_summarized=False).update(is_summarized=True)
                report.kept += 1
                report.mark(header.header_id, "kept")
            elif not force and header.stored_status in REUSABLE_STATUSES and header.stored_fingerprint == fingerprint:
                DailyRequisitionSummaryHeader.objects.filter(pk=header.header_id, is_summarized=False).update(is_summarized=True)
                report.skipped += 1
                report.mark(header.header_id, "reused")
            else:
                pending.append((header, fingerprint))
        report.items_pending = sum(len(h.items) for h, _ in pending)
        notify(report)
        if not pending:
            report.message = "Every summary is already up to date."
            return report

        try:
            placement = detect_placement(self.client, self.config["MAX_CONCURRENCY"])
            # Every run, not only when placement is looked up: whatever loaded the model last
            # may have used another context size, and the reload must happen here, alone,
            # rather than under the parallel prompts below.
            self.client.ensure_loaded()
            report.mode, report.concurrency = placement.mode, min(placement.concurrency, len(pending))
            chunk_size = chunk_size_for(placement, self.config["CHUNK_SIZE"])
            report.estimated_seconds = round(estimated_seconds(report.items_pending, placement.mode) / max(report.concurrency, 1))
            if placement.mode in ("cpu", "hybrid", "configured") and hasattr(self.client, "request_timeout"):
                # CPU generation is several times slower; don't time out a call that is progressing.
                self.client.request_timeout = max(self.config["TIMEOUT"], CPU_REQUEST_TIMEOUT)
        except SummarizerUnavailable as exc:
            logger.error(f"Summarizer unavailable, writing template summaries: {exc}")
            report.llm_available, report.message = False, str(exc)
            report.mode, report.concurrency = "offline", 0
        notify(report)

        if not report.llm_available:
            for header, fingerprint in pending:
                phrases = {f.id: render_template(f) for f in header.items}
                self._save(header.header_id, assemble(header.items, phrases), SummaryStatus.FALLBACK, fingerprint)
                report.fallback += 1
                report.items_done += len(header.items)
                report.mark(header.header_id, "fallback")
            notify(report)
            return report

        state = {}

        def phrase(header_id, chunk):
            # Runs on a worker thread: only flips a flag the main thread publishes.
            if report.projects[header_id]["state"] == "queued":
                report.projects[header_id]["state"] = "thinking"
            return self._phrase_chunk(chunk)

        with ThreadPoolExecutor(max_workers=report.concurrency, thread_name_prefix="req-summary") as pool:
            futures = {}
            for header, fingerprint in pending:
                chunks = _chunks(header.items, chunk_size)
                state[header.header_id] = {"header": header, "fingerprint": fingerprint, "left": len(chunks), "phrases": {}, "fallbacks": 0}
                for chunk in chunks:
                    futures[pool.submit(phrase, header.header_id, chunk)] = (header.header_id, len(chunk))

            outstanding = set(futures)
            while outstanding:
                # Wake at least every HEARTBEAT seconds so "thinking" shows up while a slow
                # (CPU) call is still generating, not only when it returns.
                finished, outstanding = wait(outstanding, timeout=HEARTBEAT_SECONDS, return_when=FIRST_COMPLETED)
                for future in finished:
                    header_id, size = futures[future]
                    entry = state[header_id]
                    header = entry["header"]
                    try:
                        phrases, fallbacks = future.result()
                    except Exception as exc:
                        logger.error(f"Summarizer chunk failed for header {header_id}: {exc}", exc_info=True)
                        phrases, fallbacks = {}, -1
                    entry["left"] -= 1
                    report.items_done += size
                    if fallbacks < 0:
                        entry["failed"] = True
                    else:
                        entry["phrases"].update(phrases)
                        entry["fallbacks"] += fallbacks
                    if entry["left"]:
                        continue

                    if entry.get("failed"):
                        DailyRequisitionSummaryHeader.objects.filter(pk=header_id).update(
                            summary_status=SummaryStatus.FAILED, is_summarized=True,
                        )
                        report.failed += 1
                        report.mark(header_id, "failed")
                    else:
                        status = SummaryStatus.FALLBACK if entry["fallbacks"] else SummaryStatus.SUCCESS
                        self._save(header_id, assemble(header.items, entry["phrases"]), status, entry["fingerprint"])
                        if entry["fallbacks"]:
                            report.fallback += 1
                            report.mark(header_id, "fallback")
                        else:
                            report.done += 1
                            report.mark(header_id, "done")
                notify(report)

                if deadline and time.time() > deadline:
                    for future in outstanding:
                        future.cancel()
        return report
