"""已签补记的读取、停借与签核写入。"""

from sqlalchemy import select

from src.models.signed import SignedCell


def load_signed(session, dataset_id):
    """返回 {(reading_id, field): 已签补记 dict}，供领域层判断可借用供体。"""
    rows = session.scalars(select(SignedCell).where(SignedCell.dataset_id == dataset_id))
    return {(row.reading_id, row.field): {
        'value': row.value, 'donors': row.donors, 'nearest_distance': row.nearest_distance,
        'lineage': row.lineage, 'status': row.status, 'id': row.id,
        'signed_run_id': row.signed_run_id} for row in rows}


def stop_affected(session, dataset_id, reading_id, field):
    """上游实测更新：谱系里借过该实测值的已签补记全部停借，等待重算合格。"""
    affected = session.scalars(select(SignedCell).where(
        SignedCell.dataset_id == dataset_id, SignedCell.status == 'active'))
    stopped = []
    for cell in affected:
        if any(root[0] == reading_id and root[1] == field for root in cell.lineage):
            cell.status = 'stopped'
            stopped.append(cell)
    return stopped


def upsert_signed(session, dataset_id, cell, source_run_id, signed_run_id, signed_at):
    existing = session.scalar(select(SignedCell).where(
        SignedCell.dataset_id == dataset_id, SignedCell.reading_id == cell['reading_id'],
        SignedCell.field == cell['field']).with_for_update())
    if existing is None:
        existing = SignedCell(dataset_id=dataset_id, reading_id=cell['reading_id'],
                              field=cell['field'])
        session.add(existing)
    existing.value = cell['proposed_value']
    existing.donors = cell['donors']
    existing.nearest_distance = cell['nearest_distance']
    existing.lineage = cell['lineage']
    existing.status = 'active'
    existing.source_run_id = source_run_id
    existing.signed_run_id = signed_run_id
    existing.signed_at = signed_at
    return existing
