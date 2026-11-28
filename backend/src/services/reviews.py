from fastapi import HTTPException
from sqlalchemy import select

from src.constants.workflow import RunStatus
from src.models.review import Review
from src.models.run import Run
from src.services import signed as signed_service
from src.services.audit import record
from src.utils.time import utc_stamp


def review_info(review):
    return {'run_id': review.run_id, 'decision': review.decision, 'note': review.note, 'created_at': review.created_at}


def submit(session, run_id, payload, actor):
    run = session.scalar(select(Run).where(Run.id == run_id).with_for_update())
    if not run:
        raise LookupError('找不到运行')
    if run.status != RunStatus.COMPLETED or session.get(Review, run_id):
        raise HTTPException(409, '仅可复核一次，且计算必须成功完成')
    stamp = utc_stamp()
    review = Review(run_id=run_id, reviewer_id=actor.id, decision=payload.decision,
                    note=payload.note, created_at=stamp)
    session.add(review)
    if payload.decision == 'approved':
        # 更正与签核同时提交：此时 run.result 已包含全部签核前入账更正。
        for cell in run.result['cells']:
            if cell['proposed_value'] is None:
                continue
            signed_service.upsert_signed(session, run.dataset_id, cell, run.id, run.id, stamp)
        # 冻结正式交班表，旧表此后照原值下载，不受后续上游更新影响。
        run.frozen_export = run.result
    record(session, 'review.' + payload.decision, run_id, actor.id)
    session.commit()
    return review_info(review)
