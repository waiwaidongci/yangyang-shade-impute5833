"""签核前入账的人工更正：随签核一并提交，更新后按实测口径参与借用。"""

from fastapi import HTTPException
from sqlalchemy import select

from src.constants.workflow import RunStatus
from src.domain.settings import FIELDS
from src.models.dataset import Dataset
from src.models.review import Review
from src.models.run import Run
from src.services.audit import record
from src.utils.time import utc_stamp


def add_correction(session, run_id, payload, actor):
    run = session.scalar(select(Run).where(Run.id == run_id).with_for_update())
    if run is None:
        raise LookupError('找不到运行')
    if run.status != RunStatus.COMPLETED:
        raise HTTPException(409, '仅可对计算完成的运行提交更正')
    # 更正与签核同时提交：一旦签核，正式交班表已冻结，更正只能落到后续重算运行。
    if session.get(Review, run_id) is not None:
        raise HTTPException(409, '该运行已签核冻结，请在重算运行上提交更正')
    if payload.field not in FIELDS:
        raise ValueError('更正字段不在仪器字段范围内')
    bounds = FIELDS[payload.field]
    if not bounds[0] <= payload.value <= bounds[1]:
        raise ValueError(f'{payload.field} 更正值超出仪器量程 {bounds}')
    dataset = session.get(Dataset, run.dataset_id)
    target = next((row for row in dataset.rows
                   if row['reading_id'] == payload.reading_id and row[payload.field] is None), None)
    if target is None:
        raise LookupError('更正目标必须是该台账中的缺测单元')
    key = f'{payload.reading_id}|{payload.field}'
    corrections = dict(run.corrections or {})
    corrections[key] = {'reading_id': payload.reading_id, 'field': payload.field,
                        'value': payload.value, 'note': payload.note,
                        'created_at': utc_stamp(), 'actor_id': actor.id}
    run.corrections = corrections
    # 更正与签核同时提交：重算结果，签核前入账的更正全部体现在结果里。
    from src.services.execution import recalculate
    recalculate(session, run)
    record(session, 'correction.submitted', run.id, actor.id)
    session.commit()
    return {'run_id': run.id, **corrections[key]}
