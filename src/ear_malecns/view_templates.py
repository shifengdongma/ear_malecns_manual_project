"""Render current UI over frozen results without modifying scientific artifacts."""
import base64
import json
from pathlib import Path

PACKAGE = Path(__file__).parent


def workbench_html():
    template = (PACKAGE / 'workbench_template.html').read_text(encoding='utf-8')
    script = (PACKAGE / 'workbench_sync.js').read_text(encoding='utf-8')
    evidence = (PACKAGE / 'workbench_evidence.js').read_text(encoding='utf-8')
    return template.replace('/*SYNC_SCRIPT*/', script).replace('/*EVIDENCE_SCRIPT*/', evidence)


def research_html(data, figure):
    template = (PACKAGE / 'research_report_template.html').read_text(encoding='utf-8')
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c')
    return template.replace('/*RESULTS*/', payload).replace('FIGURE_DATA', base64.b64encode(figure).decode())


def study_html(data, *, online=False):
    template = (PACKAGE / 'mechanism_study_template.html').read_text(encoding='utf-8')
    script = (PACKAGE / 'mechanism_study.js').read_text(encoding='utf-8')
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c')
    return (template.replace('%%ONLINE%%', 'true' if online else 'false')
            .replace('/*STUDY_SCRIPT*/', script).replace('/*STUDY_RESULTS*/', payload))
