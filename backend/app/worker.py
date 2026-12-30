"""The background worker: `python -m app.worker`. Start more copies to run more campaigns at once."""

import logging
import os
import signal
import socket
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import Engine, select

from app import tracing
from app.agents.models import build_model
from app.agents.runtime import AgentRuntime
from app.config import Settings, get_settings
from app.db import make_engine, tenant_session
from app.knowledge.index import KnowledgeIndex
from app.models.tables import AgentExecution, AgentTask
from app.orchestration.assist import AssistRun
from app.orchestration.campaign import CampaignRun
from app.orchestration.find import FindRun
from app.orchestration.run import AgentRun
from app.orchestration.store import LEASE, Lease, LeaseLost, RunStore, claim
from app.schemas.contracts import RunMode
from app.services.model_settings import for_run
from app.services.retention import purge_all
from app.tools.gateway import Gateway
from app.tools.sources import built_in

log = logging.getLogger("onduai.worker")
POLL_SECONDS = 1.0
HOUSEKEEPING_SECONDS = 3600.0


class Worker:
    def __init__(self, engine: Engine, settings: Settings, runtime: AgentRuntime | None = None):
        self._engine, self._settings = engine, settings
        self._index = KnowledgeIndex(engine, settings)
        self._runtime = runtime  # given by tests; otherwise made for each run, because each may use another model
        self.name = f"{socket.gethostname()}:{os.getpid()}"
        self._stop = threading.Event()
        self._active: set[RunStore] = set()

    def run_next(self) -> bool:
        """Do one job. False when there is nothing to do."""
        lease = claim(self._engine, self.name)
        if lease is None:
            return False
        self._work(lease)
        return True

    def serve(self) -> None:
        log.info("worker %s is ready", self.name)
        with ThreadPoolExecutor(self._settings.worker_runs + 2, thread_name_prefix="run") as pool:
            pool.submit(self._warm_then_index)
            pool.submit(self._housekeeping)
            for _ in range(self._settings.worker_runs):
                pool.submit(self._loop, self.run_next)
        log.info("worker %s stopped", self.name)

    def stop(self) -> None:
        self._stop.set()
        for store in list(self._active):
            store.stopping.set()

    def _warm_then_index(self) -> None:
        try:
            self._index.warm_up()
        except Exception:  # campaigns still run; indexing tries again by itself
            log.exception("the search models could not be loaded")
        try:
            if count := self._index.queue_outdated():
                log.info("%s documents will be indexed again with %s", count, self._index.version)
        except Exception:
            log.exception("could not check which documents need a new index")
        self._loop(self._index.run_next)

    def _housekeeping(self) -> None:
        while not self._stop.is_set():
            try:
                purge_all(self._engine, self._settings)
            except Exception:
                log.exception("housekeeping failed")
            self._stop.wait(HOUSEKEEPING_SECONDS)

    def _loop(self, work: Callable[[], bool]) -> None:
        while not self._stop.is_set():
            try:
                if not work():
                    self._stop.wait(POLL_SECONDS)
            except Exception:  # keep serving: the lease expires and the job is taken up again
                log.exception("job failed")
                self._stop.wait(POLL_SECONDS)

    def _work(self, lease: Lease) -> None:
        with tenant_session(self._engine, lease.organisation_id) as session:
            execution_id, name, chosen = session.execute(
                select(
                    AgentExecution.id,
                    AgentExecution.snapshot["kind"].astext,
                    AgentExecution.snapshot["modelSettingsId"].astext,
                )
                .join(AgentTask, AgentTask.execution_id == AgentExecution.id)
                .where(AgentTask.id == lease.task_id)
            ).one()
            settings = for_run(session, self._settings, chosen)
        gateway = Gateway(self._engine, settings, built_in(self._engine, self._index, settings))
        runtime = self._runtime or AgentRuntime(self._engine, settings, gateway, build_model(settings))
        kind: type[AgentRun] = CampaignRun if name is None else FindRun if name == "FIND" else AssistRun
        store = RunStore(self._engine, lease, execution_id)
        self._active.add(store)
        if self._stop.is_set():
            store.stopping.set()
        done = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(store, done), daemon=True)
        beat.start()
        tools = gateway.available(RunMode(settings.data_mode.upper()))
        started = time.monotonic()
        try:
            with tracing.span(
                f"run {name or 'CAMPAIGN'}", execution_id, own=execution_id, provider=settings.model_provider
            ):
                kind(self._engine, settings, runtime, tools, store).execute()
            log.info("run %s ended after %.1fs", execution_id, time.monotonic() - started)
        except LeaseLost:
            store.release()  # does nothing if another worker already has the job
            log.info("run %s was handed back", execution_id)
        finally:
            done.set()
            beat.join()
            self._active.discard(store)

    @staticmethod
    def _heartbeat(store: RunStore, done: threading.Event) -> None:
        while not done.wait(LEASE.total_seconds() / 3):
            try:
                store.renew()
            except Exception:
                log.exception("could not renew the lease")  # saving fails safely if it expires


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # ADK logs whole exceptions, which can hold prompt text. Our own log has the code and the type.
    logging.getLogger("google_adk").setLevel(logging.CRITICAL)
    settings = get_settings()
    tracing.start(settings, "worker")
    worker = Worker(make_engine(settings.database_url.get_secret_value()), settings)
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: worker.stop())
    worker.serve()


if __name__ == "__main__":
    main()
