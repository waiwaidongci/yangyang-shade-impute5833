"""同档供体选择：标准化距离、倒数加权、单实测累计权重过半拦截与借用谱系。"""

from collections import defaultdict
from dataclasses import dataclass, field as dc_field
from math import sqrt
from statistics import median, pstdev

from .settings import FIELDS, WEIGHT_CAP, WEIGHT_TOLERANCE


@dataclass
class Reference:
    rows: list
    scales: dict
    medians: dict


@dataclass
class Donor:
    reading_id: str
    field: str
    distance: float
    value: float
    # roots 为 None 表示该值来自供体本行实测；否则是已签补记展开后的实测根谱系。
    roots: list | None = None


@dataclass
class Plan:
    value: float | None
    donors: int
    nearest: float | None
    reason: str
    roots: list = dc_field(default_factory=list)
    donor_ids: list = dc_field(default_factory=list)


def fit_reference(rows, k):
    groups = defaultdict(list)
    for row in rows:
        groups[row['shade_class']].append(row)
    if not groups:
        raise ValueError('缺少训练批')
    references = {}
    for key, members in groups.items():
        columns = {field: [row[field] for row in members] for field in FIELDS}
        if len(members) >= k:
            references[key] = Reference(members, {field: pstdev(values) for field, values in columns.items()},
                                        {field: median(values) for field, values in columns.items()})
    if not references:
        raise ValueError('没有遮阳网档位达到所选邻居数')
    return references


def _anchors(row, target, reference):
    return [field for field in FIELDS if field != target and row[field] is not None
            and reference.scales[field] > 0]


def _distance(row, donor_row, anchors, reference):
    squared = [((row[field] - donor_row[field]) ** 2) / reference.scales[field] ** 2 for field in anchors]
    return sqrt(sum(squared) / len(squared))


def _inverse_weights(group):
    shortest = group[0].distance
    raw = [shortest / donor.distance for donor in group]
    total = sum(raw)
    return [weight / total for weight in raw]


def expand_roots(choices):
    """把含已签补记的供体权重沿借用关系展开到实测根，累计同一实测值的各路权重。"""
    cumulative = defaultdict(float)
    for weight, donor in choices:
        if donor.roots is None:
            cumulative[(donor.reading_id, donor.field)] += weight
        else:
            for reading_id, field, share in donor.roots:
                cumulative[(reading_id, field)] += weight * share
    return dict(cumulative)


def _compliant(roots):
    return max(roots.values(), default=0.0) <= WEIGHT_CAP + WEIGHT_TOLERANCE


def select_donors(candidates, k):
    """在保留原近邻个数与倒数加权的前提下，选合规且总距离最短的供体组。"""
    candidates = sorted(candidates, key=lambda donor: (donor.distance, donor.reading_id))
    zeros = [donor for donor in candidates if donor.distance == 0.0]
    if len(zeros) >= 2:
        weights = [1.0 / len(zeros)] * len(zeros)
        roots = expand_roots(list(zip(weights, zeros)))
        if _compliant(roots):
            return zeros, weights, roots, ''
    # 零距离供体无法被倒数加权稀释（单点权重恒为 1），合规组合只能取正距离供体。
    positives = [donor for donor in candidates if donor.distance > 0.0]
    if len(positives) < 2:
        return None, None, None, '合规供体不足：单一实测权重无法降到一半以内'
    start = max(2, min(k, len(positives)))
    for size in range(start, len(positives) + 1):
        group = positives[:size]
        weights = _inverse_weights(group)
        roots = expand_roots(list(zip(weights, group)))
        if _compliant(roots):
            return group, weights, roots, ''
    return None, None, None, '最近供体组合的单一实测累计权重均超过一半，转人工补测'


def plan_cell(row, target, references, k, min_anchors, donor_rows, signed):
    reference = references.get(row['shade_class'])
    if reference is None:
        return Plan(None, 0, None, '同档训练读数不足')
    anchors = _anchors(row, target, reference)
    if len(anchors) < min_anchors:
        return Plan(None, 0, None, '有效已测字段不足')
    candidates = []
    for donor_row in donor_rows.get(row['shade_class'], ()):
        if donor_row['reading_id'] == row['reading_id']:
            continue
        # 供体必须在目标行的全部有效锚点字段上有实测值，缺测锚点无法参与标准化距离。
        if any(donor_row[field] is None for field in anchors):
            continue
        if donor_row[target] is not None:
            donor = Donor(donor_row['reading_id'], target,
                          _distance(row, donor_row, anchors, reference), donor_row[target])
        else:
            signed_cell = signed.get((donor_row['reading_id'], target))
            if not signed_cell or signed_cell['status'] != 'active':
                continue
            donor = Donor(donor_row['reading_id'], target,
                          _distance(row, donor_row, anchors, reference),
                          signed_cell['value'], [tuple(item) for item in signed_cell['lineage']])
        candidates.append(donor)
    if not candidates:
        return Plan(None, 0, None, '同档没有可用的实测或已签供体')
    group, weights, roots, reason = select_donors(candidates, k)
    if group is None:
        return Plan(None, 0, candidates[0].distance, reason)
    value = sum(weight * donor.value for weight, donor in zip(weights, group))
    ordered = sorted(roots.items(), key=lambda item: (-item[1], item[0][0], item[0][1]))
    return Plan(value, len(group), group[0].distance, '',
                [(reading_id, field, share) for (reading_id, field), share in ordered],
                [donor.reading_id for donor in group])


def predict(row, target, references, k, min_anchors):
    """留出遮挡回测专用：仅允许冻结训练批供体，不接入已签补记。"""
    donor_rows = {key: reference.rows for key, reference in references.items()}
    return plan_cell(row, target, references, k, min_anchors, donor_rows, {})
