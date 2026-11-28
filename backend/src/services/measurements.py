"""上游实测更新：改原值、停借受牵连的已签补记，并自动沿借用关系发起重算。"""

import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from src.constants.workflow import Decision, RunStatus
from src.domain.settings import FIELDS
from src.models.dataset import Dataset
from src.models.review import Review
from src.models.run import Run
from src.services import signed as signed_service
from src.services.audit import record
from src.services.queue import notify_worker
from src.utils.time import utc_stamp


def update_measurement(session, dataset_id, payload, actor):
    dataset = session.get(Dataset, dataset_id)
    if dataset is None:
        raise LookupError('找不到来源台账')
    if payload.field not in FIELDS:
        raise ValueError('更新字段不在仪器字段范围内')
    bounds = FIELDS[payload.field]
    if not bounds[0] <= payload.value <= bounds[1]:
        raise ValueError(f'{payload.field} 实测值超出仪器量程 {bounds}')
    rows = dataset.rows
    target = next((row for row in rows if row['reading_id'] == payload.reading_id), None)
    if target is None:
        raise LookupError('读数编号不在该台账中')
    if target[payload.field] is None:
        raise HTTPException(409, '缺测单元请通过更正或回台补测流程入账')
    previous = target[payload.field]
    target[payload.field] = payload.value
    # JSON 列为就地修改，必须显式标记，否则新值不会落库。
    flag_modified(dataset, 'rows')
    encoded = json.dumps(rows, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    dataset.checksum = hashlib.sha256(encoded).hexdigest()

    # 沿借用关系停借：谱系含该实测根的活动已签补记，重算合格前不得再被借用。
    stopped = signed_service.stop_affected(session, dataset_id, payload.reading_id, payload.field)
    last_approved = session.scalar(
        select(Run).join(Review, Review.run_id == Run.id)
        .where(Run.dataset_id == dataset_id, Review.decision == Decision.APPROVED)
        .order_by(Run.id.desc()).limit(1))
    run = Run(label=f'上游实测更新重算：{payload.reading_id} {payload.field}',
              dataset_id=dataset_id, created_by=actor.id, created_at=utc_stamp(),
              status=RunStatus.QUEUED, settings={},
              recompute_of=last_approved.id if last_approved else None)
    session.add(run)
    session.flush()
    record(session, 'measurement.updated', dataset_id, actor.id)
    record(session, 'signed.stopped', run.id, actor.id)
    session.commit()
    notify_worker()
    return {'dataset_id': dataset_id, 'reading_id': payload.reading_id, 'field': payload.field,
            'previous_value': previous, 'new_value': payload.value,
            'stopped_cells': [f'{cell.reading_id}|{cell.field}' for cell in stopped],
            'recompute_run_id': run.id}
