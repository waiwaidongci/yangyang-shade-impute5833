import json
import logging

from sqlalchemy import select, update

from src.config.database import Session
from src.constants.workflow import RunStatus
from src.domain.project import analyze
from src.models.dataset import Dataset
from src.models.run import Run
from src.services import signed as signed_service
from src.services.audit import record


def recover_jobs():
    with Session.begin() as session:
        session.execute(update(Run).where(Run.status == RunStatus.RUNNING).values(status=RunStatus.QUEUED))


def claim():
    with Session.begin() as session:
        run = session.scalar(select(Run).where(Run.status == RunStatus.QUEUED)
                             .order_by(Run.id).limit(1).with_for_update(skip_locked=True))
        if run is None:
            return None
        run.status = RunStatus.RUNNING
        dataset = session.get(Dataset, run.dataset_id)
        record(session, 'run.started', run.id)
        return run.id, dataset.rows, run.settings, run.corrections, run.dataset_id


def run_analyze(session, run, rows):
    """在给定事务内按当前已签借用关系和已入账更正重算结果，并回写到运行。"""
    signed_map = signed_service.load_signed(session, run.dataset_id)
    result = analyze(rows, run.settings, signed=signed_map, corrections=run.corrections or {})
    json.dumps(result, ensure_ascii=False, allow_nan=False)
    run.result = result
    return result


def recalculate(session, run):
    dataset = session.get(Dataset, run.dataset_id)
    run_analyze(session, run, dataset.rows)
    run.error = None


def execute(job):
    run_id, rows, _settings, corrections, dataset_id = job
    result = None
    error_message = None
    try:
        with Session() as session:
            signed_map = signed_service.load_signed(session, dataset_id)
        result = analyze(rows, _settings, signed=signed_map, corrections=corrections)
        json.dumps(result, ensure_ascii=False, allow_nan=False)
    except ValueError as error:
        error_message = str(error)
    except Exception:
        logging.getLogger(__name__).exception('计算运行 %s 失败', run_id)
        error_message = '计算遇到内部错误，请检查台账后重试。'
    with Session.begin() as session:
        run = session.get(Run, run_id)
        run.status = RunStatus.FAILED if error_message is not None else RunStatus.COMPLETED
        run.result = result
        run.error = error_message
        record(session, 'run.' + run.status, run.id)
