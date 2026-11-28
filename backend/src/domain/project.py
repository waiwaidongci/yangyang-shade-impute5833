"""在单份台账上运行苗圃传感器补记工作流，串接已签借用、更正与停借重算。"""

from .evaluation import evaluate
from .fixtures import demo_rows
from .neighbors import fit_reference
from .records import normalize_rows
from .reports import assemble, build_donor_rows, handover
from .settings import SPEC, parse_options

__all__ = ['SPEC', 'analyze', 'demo_rows', 'normalize_rows']


def normalize_corrections(corrections):
    if isinstance(corrections, dict):
        return {tuple(key.split('|', 1)) if isinstance(key, str) else tuple(key): item
                for key, item in corrections.items()}
    return {(item['reading_id'], item['field']): item for item in (corrections or ())}


def analyze(rows, settings, signed=None, corrections=None):
    options = parse_options(settings)
    rows = normalize_rows(rows)
    training = [row for row in rows if row['partition'] == 'train']
    holdout = [row for row in rows if row['partition'] == 'holdout']
    pending = [row for row in rows if row['partition'] == 'pending']
    references = fit_reference(training, options['neighbors'])
    details, scores = evaluate(holdout, references, options)
    cells = handover(pending, references, options, signed or {}, normalize_corrections(corrections),
                     build_donor_rows(rows))
    return assemble(cells, details, scores, references)
