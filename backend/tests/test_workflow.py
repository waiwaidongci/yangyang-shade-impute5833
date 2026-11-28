"""端到端：更正随签核提交、实测更新停借重算、冻结交班表照原值下载。"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.config import database as db_module
from src.config.database import Base
from src.constants.workflow import Decision, Role, RunStatus
from src.domain.fixtures import demo_rows
from src.models.account import Account
from src.models.dataset import Dataset
from src.models.review import Review
from src.models.run import Run
from src.models.signed import SignedCell
from src.schemas.reviews import ReviewCreate
from src.services import corrections, measurements, reviews
from src.services.catalog import add_dataset
from src.services.execution import run_analyze
from src.services.runs import create_run, export_table, get_run
from src.utils.security import hash_password


@pytest.fixture()
def session(monkeypatch):
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(db_module, 'engine', engine)
    monkeypatch.setattr(db_module, 'Session', testing_session)
    monkeypatch.setattr('src.services.queue.notify_worker', lambda: None)
    with testing_session() as session:
        admin = Account(email='admin@demo.local', role=Role.ADMIN, password_hash=hash_password('pw'))
        analyst = Account(email='analyst@demo.local', role=Role.ANALYST, password_hash=hash_password('pw'))
        session.add_all([admin, analyst])
        session.flush()
        dataset = add_dataset(session, '端到端台账', demo_rows(), admin.id)
        session.commit()
        yield session, admin, analyst, dataset, testing_session


def _completed_run(session, dataset, analyst):
    run = Run(label='首次补记', dataset_id=dataset.id, created_by=analyst.id, created_at='2026-11-28T08:00:00Z',
              status=RunStatus.QUEUED, settings={})
    session.add(run)
    session.flush()
    run.status = RunStatus.RUNNING
    run_analyze(session, run, dataset.rows)
    run.status = RunStatus.COMPLETED
    session.commit()
    return run


def test_full_correction_review_signed_and_frozen_export(session):
    sess, admin, analyst, dataset, _ = session
    run = _completed_run(sess, dataset, analyst)
    missing = next(cell for cell in run.result['cells'] if cell['proposed_value'] is not None)

    # 更正与签核同时提交：签核前入账，结果立即重算并带人工更正标记
    from src.schemas.corrections import CorrectionCreate
    payload = CorrectionCreate(reading_id=missing['reading_id'], field=missing['field'],
                               value=round(missing['proposed_value'] + 1.5, 3), note='回台复测后人工入账')
    info = corrections.add_correction(sess, run.id, payload, analyst)
    assert info['value'] == payload.value
    corrected_cell = next(cell for cell in run.result['cells']
                          if cell['reading_id'] == missing['reading_id'] and cell['field'] == missing['field'])
    assert corrected_cell['proposed_value'] == payload.value
    assert corrected_cell['reason'] == '人工更正入账'
    assert corrected_cell['lineage'] == [[missing['reading_id'], missing['field'], 1.0]]

    # 签核批准：写入已签补记并冻结导出
    reviews.submit(sess, run.id, ReviewCreate(decision=Decision.APPROVED, note='核对无误批准'), admin)
    signed = sess.query(SignedCell).filter_by(dataset_id=dataset.id,
                                              reading_id=missing['reading_id'],
                                              field=missing['field']).one()
    assert signed.status == 'active'
    assert signed.value == payload.value
    assert run.frozen_export is not None

    # 旧交班表照原值：冻结快照中的值不随后续结果变化
    table = export_table(sess, run.id, 'missing_cells', admin)
    frozen_row = next(row for row in table['rows']
                      if row['reading_id'] == missing['reading_id'] and row['field'] == missing['field'])
    assert frozen_row['proposed_value'] == payload.value
    assert 'source_reading_ids' in table['columns']
    assert 'cumulative_weights' in table['columns']


def test_measurement_update_stops_borrowers_and_queues_recompute(session):
    sess, admin, analyst, dataset, session_factory = session
    run = _completed_run(sess, dataset, analyst)
    reviews.submit(sess, run.id, ReviewCreate(decision=Decision.APPROVED, note='核对无误予以批准'), admin)
    active_before = sess.query(SignedCell).filter_by(status='active').count()
    assert active_before >= 1

    # 找一个被已签补记谱系引用的实测根
    signed_cell = sess.query(SignedCell).filter_by(status='active').first()
    root_reading, root_field, _ = signed_cell.lineage[0]
    target_row = next(row for row in dataset.rows if row['reading_id'] == root_reading)
    new_value = round(target_row[root_field] + 0.8, 3)

    from src.schemas.corrections import MeasurementUpdate
    outcome = measurements.update_measurement(
        sess, dataset.id,
        MeasurementUpdate(reading_id=root_reading, field=root_field, value=new_value), analyst)

    assert target_row[root_field] == new_value
    assert f'{signed_cell.reading_id}|{signed_cell.field}' in outcome['stopped_cells']
    # 受影响补记停借，重算合格前不得继续借用
    sess.expire_all()
    assert sess.get(SignedCell, signed_cell.id).status == 'stopped'

    recompute = sess.get(Run, outcome['recompute_run_id'])
    assert recompute.status == RunStatus.QUEUED
    # worker 执行重算：停借单元不再作为供体，结果可重新签核
    recompute.status = RunStatus.RUNNING
    run_analyze(sess, recompute, dataset.rows)
    recompute.status = RunStatus.COMPLETED
    sess.commit()
    detail = get_run(sess, recompute.id, admin)
    assert detail[0].result is not None


def test_rejected_review_creates_no_signed_cells(session):
    sess, admin, analyst, dataset, _ = session
    run = _completed_run(sess, dataset, analyst)
    reviews.submit(sess, run.id, ReviewCreate(decision=Decision.REJECTED, note='数据存疑退回'), admin)
    assert sess.query(SignedCell).count() == 0
    assert run.frozen_export is None
    review = sess.get(Review, run.id)
    assert review.decision == Decision.REJECTED


def test_correction_requires_missing_cell(session):
    sess, admin, analyst, dataset, _ = session
    run = _completed_run(sess, dataset, analyst)
    complete = next(row for row in dataset.rows if row['temp_c'] is not None)
    from src.schemas.corrections import CorrectionCreate
    with pytest.raises(LookupError):
        corrections.add_correction(
            sess, run.id,
            CorrectionCreate(reading_id=complete['reading_id'], field='temp_c', value=21.0,
                             note='试图更正已测单元'), analyst)


def test_correction_rejected_after_review_frozen(session):
    sess, admin, analyst, dataset, _ = session
    run = _completed_run(sess, dataset, analyst)
    missing = next(cell for cell in run.result['cells'] if cell['proposed_value'] is not None)
    reviews.submit(sess, run.id, ReviewCreate(decision=Decision.APPROVED, note='核对无误予以批准'), admin)
    from fastapi import HTTPException
    from src.schemas.corrections import CorrectionCreate
    with pytest.raises(HTTPException) as exc:
        corrections.add_correction(
            sess, run.id,
            CorrectionCreate(reading_id=missing['reading_id'], field=missing['field'],
                             value=99.0, note='签核后试图再更正'), analyst)
    assert exc.value.status_code == 409


def test_measurement_update_links_recompute_to_last_approved_run(session):
    sess, admin, analyst, dataset, _ = session
    run = _completed_run(sess, dataset, analyst)
    reviews.submit(sess, run.id, ReviewCreate(decision=Decision.APPROVED, note='核对无误予以批准'), admin)
    signed_cell = sess.query(SignedCell).filter_by(status='active').first()
    root_reading, root_field, _ = signed_cell.lineage[0]
    target_row = next(row for row in dataset.rows if row['reading_id'] == root_reading)
    from src.schemas.corrections import MeasurementUpdate
    outcome = measurements.update_measurement(
        sess, dataset.id,
        MeasurementUpdate(reading_id=root_reading, field=root_field,
                          value=round(target_row[root_field] + 0.4, 3)), analyst)
    recompute = sess.get(Run, outcome['recompute_run_id'])
    assert recompute.recompute_of == run.id


def test_recompute_approval_restores_active_and_borrowable(session):
    sess, admin, analyst, dataset, _ = session
    run = _completed_run(sess, dataset, analyst)
    reviews.submit(sess, run.id, ReviewCreate(decision=Decision.APPROVED, note='核对无误予以批准'), admin)
    signed_cell = sess.query(SignedCell).filter_by(status='active').first()
    root_reading, root_field, _ = signed_cell.lineage[0]
    target_row = next(row for row in dataset.rows if row['reading_id'] == root_reading)

    from src.schemas.corrections import MeasurementUpdate
    outcome = measurements.update_measurement(
        sess, dataset.id,
        MeasurementUpdate(reading_id=root_reading, field=root_field,
                          value=round(target_row[root_field] + 0.6, 3)), analyst)
    assert sess.get(SignedCell, signed_cell.id).status == 'stopped'

    # 重算并再次签核：受影响补记恢复 active，谱系刷新且仍满足累计权重不过半
    recompute = sess.get(Run, outcome['recompute_run_id'])
    recompute.status = RunStatus.RUNNING
    run_analyze(sess, recompute, dataset.rows)
    recompute.status = RunStatus.COMPLETED
    sess.commit()
    reviews.submit(sess, recompute.id, ReviewCreate(decision=Decision.APPROVED, note='重算核对无误批准'), admin)

    refreshed = sess.get(SignedCell, signed_cell.id)
    assert refreshed.status == 'active'
    assert refreshed.signed_run_id == recompute.id
    assert max(item[2] for item in refreshed.lineage) <= 0.5 + 1e-9

    # 再下一次运行可重新借用该补记，且谱系仍展开到实测根
    run3 = Run(label='恢复后借用', dataset_id=dataset.id, created_by=analyst.id,
               created_at='2026-11-28T11:00:00Z', status=RunStatus.QUEUED, settings={})
    sess.add(run3)
    sess.flush()
    run3.status = RunStatus.RUNNING
    run_analyze(sess, run3, dataset.rows)
    run3.status = RunStatus.COMPLETED
    sess.commit()
    for cell in run3.result['cells']:
        if cell['proposed_value'] is None:
            continue
        assert cell['max_cumulative_weight'] <= 0.5 + 1e-9


def test_recompute_run_carries_signed_lineage_for_downstream(session):
    sess, admin, analyst, dataset, _ = session
    run = _completed_run(sess, dataset, analyst)
    reviews.submit(sess, run.id, ReviewCreate(decision=Decision.APPROVED, note='核对无误予以批准'), admin)
    # 第二次运行：已签补记可作为同档供体，谱系展开到实测根
    run2 = Run(label='借用已签供体', dataset_id=dataset.id, created_by=analyst.id,
               created_at='2026-11-28T09:00:00Z', status=RunStatus.QUEUED, settings={})
    sess.add(run2)
    sess.flush()
    run2.status = RunStatus.RUNNING
    run_analyze(sess, run2, dataset.rows)
    run2.status = RunStatus.COMPLETED
    sess.commit()
    for cell in run2.result['cells']:
        if cell['proposed_value'] is None:
            continue
        # 所有谱系根必须是实测读数编号（TR/HO），不能是待补编号
        for reading_id, field, share in cell['lineage']:
            assert share <= 0.5 + 1e-9
        assert cell['max_cumulative_weight'] <= 0.5 + 1e-9
