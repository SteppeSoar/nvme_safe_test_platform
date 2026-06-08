from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.config import ThresholdConfig
from app.core.models import Finding, TestResult


def _load_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _normalize_baseline_payload(payload: dict[str, Any]) -> dict[str, float]:
    if isinstance(payload.get('metrics'), dict):
        return payload['metrics']
    return {key: value for key, value in payload.items() if isinstance(value, (int, float))}


def extract_run_results(report_payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [result for result in report_payload.get('results', []) if result.get('name', '').startswith('fio-safe-performance')]


def _extract_run_result(report_payload: dict[str, Any], scenario: str | None = None) -> dict[str, Any]:
    run_results = extract_run_results(report_payload)
    if scenario:
        for result in run_results:
            if str(result.get('details', {}).get('scenario', '')).strip() == scenario:
                return result
        return {}
    if len(run_results) == 1:
        return run_results[0]
    return {}


def _extract_run_metrics(report_payload: dict[str, Any], scenario: str | None = None) -> dict[str, float]:
    result = _extract_run_result(report_payload, scenario)
    metrics = result.get('details', {}).get('metrics', {})
    return metrics if isinstance(metrics, dict) else {}


def list_scenarios_in_payload(report_payload: dict[str, Any]) -> list[str]:
    scenarios: list[str] = []
    for result in extract_run_results(report_payload):
        scenario = str(result.get('details', {}).get('scenario', '')).strip()
        if scenario and scenario not in scenarios:
            scenarios.append(scenario)
    return scenarios


def extract_scenario_from_payload(report_payload: dict[str, Any], scenario: str | None = None) -> str:
    result = _extract_run_result(report_payload, scenario)
    details = result.get('details', {})
    scenario = str(details.get('scenario', '')).strip()
    if scenario:
        return scenario
    fio_config = details.get('fio_config', {})
    if isinstance(fio_config, dict) and fio_config:
        from app.modules.fio_runner import build_fio_scenario_name

        return build_fio_scenario_name(fio_config)
    scenarios = list_scenarios_in_payload(report_payload)
    if len(scenarios) == 1:
        return scenarios[0]
    return ''


def scenario_baseline_path(baseline_dir: str | Path, scenario: str) -> Path:
    return Path(baseline_dir) / f'{scenario}.json'


def list_baseline_entries(baseline_dir: str | Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for path in sorted(Path(baseline_dir).glob('*.json')):
        try:
            payload = _load_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        entries.append(
            {
                'scenario': payload.get('scenario', path.stem),
                'path': str(path),
                'created_at': payload.get('created_at', ''),
                'source_report': payload.get('source_report', ''),
                'metrics': payload.get('metrics', {}),
            }
        )
    return entries


def collect_run_history(report_dir: str | Path) -> dict[str, list[dict[str, Any]]]:
    history_by_scenario: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(Path(report_dir).glob('*.json')):
        try:
            payload = _load_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        if payload.get('mode') != 'run':
            continue
        generated_at = str(payload.get('generated_at', ''))
        hostname = payload.get('hostname', 'unknown')
        for result in extract_run_results(payload):
            details = result.get('details', {})
            scenario = str(details.get('scenario', '')).strip()
            metrics = details.get('metrics', {})
            if not scenario or not isinstance(metrics, dict) or not metrics:
                continue
            history_by_scenario.setdefault(scenario, []).append(
                {
                    'scenario': scenario,
                    'report': str(path),
                    'generated_at': generated_at,
                    'hostname': hostname,
                    'status': result.get('status', 'unknown'),
                    'metrics': metrics,
                }
            )
    for scenario in history_by_scenario:
        history_by_scenario[scenario].sort(key=lambda item: item.get('generated_at', ''))
    return history_by_scenario


def find_latest_run_report_for_scenario(report_dir: str | Path, scenario: str) -> dict[str, Any] | None:
    history = collect_run_history(report_dir).get(scenario, [])
    if not history:
        return None
    return history[-1]


def resolve_scenario_baseline(
    baseline_path: str | None,
    scenario: str | None,
    baseline_dir: str | Path,
) -> str | None:
    if baseline_path:
        return baseline_path
    if not scenario:
        return None
    candidate = scenario_baseline_path(baseline_dir, scenario)
    if candidate.exists():
        return str(candidate)
    return None


def _derive_status(findings: list[Finding]) -> str:
    if any(item.severity == 'fail' for item in findings):
        return 'fail'
    if any(item.severity == 'warn' for item in findings):
        return 'warn'
    return 'pass'


def _status_rank(status: str) -> int:
    ranks = {'fail': 0, 'warn': 1, 'pass': 2, 'skipped': 3}
    return ranks.get(status, 4)


def _risk_cause_label(message: str) -> str:
    text = str(message).strip()
    if not text:
        return 'unknown'
    for marker in (' dropped ', ' increased '):
        if marker in text:
            return text.split(marker, 1)[0].strip()
    return text


def _build_regression_findings(
    metrics: dict[str, float],
    baseline_metrics: dict[str, float],
    thresholds: ThresholdConfig,
) -> tuple[str, list[Finding], dict[str, float]]:
    findings: list[Finding] = []
    deltas: dict[str, float] = {}
    status = 'pass'

    def check_drop(metric_key: str, warn_pct: float, fail_pct: float, label: str) -> None:
        nonlocal status
        current = metrics.get(metric_key)
        expected = baseline_metrics.get(metric_key)
        if not current or not expected:
            return
        delta_pct = ((expected - current) / expected) * 100
        deltas[metric_key] = round(-delta_pct, 2)
        if delta_pct >= fail_pct:
            status = 'fail'
            findings.append(Finding(severity='fail', category='regression', message=f'{label} dropped {delta_pct:.2f}%'))
        elif delta_pct >= warn_pct:
            if status != 'fail':
                status = 'warn'
            findings.append(Finding(severity='warn', category='regression', message=f'{label} dropped {delta_pct:.2f}%'))

    def check_rise(metric_key: str, warn_pct: float, fail_pct: float, label: str) -> None:
        nonlocal status
        current = metrics.get(metric_key)
        expected = baseline_metrics.get(metric_key)
        if not current or not expected:
            return
        delta_pct = ((current - expected) / expected) * 100
        deltas[metric_key] = round(delta_pct, 2)
        if delta_pct >= fail_pct:
            status = 'fail'
            findings.append(Finding(severity='fail', category='regression', message=f'{label} increased {delta_pct:.2f}%'))
        elif delta_pct >= warn_pct:
            if status != 'fail':
                status = 'warn'
            findings.append(Finding(severity='warn', category='regression', message=f'{label} increased {delta_pct:.2f}%'))

    check_drop('read_iops', thresholds.iops_drop_pct_warn, thresholds.iops_drop_pct_fail, 'read IOPS')
    check_drop('write_iops', thresholds.iops_drop_pct_warn, thresholds.iops_drop_pct_fail, 'write IOPS')
    check_drop('read_bw_bytes', thresholds.bandwidth_drop_pct_warn, thresholds.bandwidth_drop_pct_fail, 'read bandwidth')
    check_drop('write_bw_bytes', thresholds.bandwidth_drop_pct_warn, thresholds.bandwidth_drop_pct_fail, 'write bandwidth')
    check_rise('read_lat_ns_mean', thresholds.latency_increase_pct_warn, thresholds.latency_increase_pct_fail, 'read latency')
    check_rise('write_lat_ns_mean', thresholds.latency_increase_pct_warn, thresholds.latency_increase_pct_fail, 'write latency')
    return status, findings, deltas


def analyze_regression(result: TestResult, baseline_path: str | None, thresholds: ThresholdConfig) -> TestResult:
    if not baseline_path:
        return TestResult(
            name='regression-analysis',
            kind='analysis',
            status='skipped',
            details={'reason': 'no baseline configured'},
            findings=[Finding(severity='info', category='analysis', message='baseline comparison skipped')],
        )

    path = Path(baseline_path)
    if not path.exists():
        return TestResult(
            name='regression-analysis',
            kind='analysis',
            status='skipped',
            details={'reason': 'baseline file not found'},
            findings=[Finding(severity='info', category='analysis', message='baseline file not found')],
        )

    baseline = _normalize_baseline_payload(_load_json(path))
    metrics = result.details.get('metrics', {})
    status, findings, deltas = _build_regression_findings(metrics, baseline, thresholds)
    return TestResult(
        name='regression-analysis',
        kind='analysis',
        status=status,
        details={'baseline': baseline_path, 'baseline_metrics': baseline, 'current_metrics': metrics, 'deltas_pct': deltas},
        findings=findings,
    )


def create_baseline_from_report(input_json: str | Path, output_json: str | Path, scenario: str | None = None) -> TestResult:
    payload = _load_json(input_json)
    metrics = _extract_run_metrics(payload, scenario)
    resolved_scenario = extract_scenario_from_payload(payload, scenario)
    if not metrics:
        available_scenarios = list_scenarios_in_payload(payload)
        message = 'no fio metrics found in input report'
        if available_scenarios and not scenario:
            message = f'multiple scenarios found, please specify one: {", ".join(available_scenarios)}'
        return TestResult(
            name='baseline-generation',
            kind='analysis',
            status='fail',
            details={'input_json': str(input_json), 'available_scenarios': available_scenarios},
            findings=[Finding(severity='fail', category='baseline', message=message)],
        )

    baseline_payload = {
        'created_at': payload.get('generated_at', ''),
        'source_report': str(input_json),
        'hostname': payload.get('hostname', 'unknown'),
        'platform': payload.get('platform', 'unknown'),
        'scenario': resolved_scenario,
        'metrics': metrics,
    }
    output = Path(output_json)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(baseline_payload, indent=2, ensure_ascii=False), encoding='utf-8')
    return TestResult(
        name='baseline-generation',
        kind='analysis',
        status='pass',
        details={'input_json': str(input_json), 'output_json': str(output), 'scenario': resolved_scenario, 'metrics': metrics},
        findings=[Finding(severity='info', category='baseline', message='baseline file generated successfully')],
    )


def create_baselines_from_report(input_json: str | Path, output_dir: str | Path) -> TestResult:
    payload = _load_json(input_json)
    run_results = extract_run_results(payload)
    generated_files: list[str] = []
    findings: list[Finding] = []

    for result in run_results:
        details = result.get('details', {})
        scenario = str(details.get('scenario', '')).strip()
        metrics = details.get('metrics', {})
        if not scenario or not isinstance(metrics, dict) or not metrics:
            continue
        output_path = scenario_baseline_path(output_dir, scenario)
        baseline_payload = {
            'created_at': payload.get('generated_at', ''),
            'source_report': str(input_json),
            'hostname': payload.get('hostname', 'unknown'),
            'platform': payload.get('platform', 'unknown'),
            'scenario': scenario,
            'metrics': metrics,
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(baseline_payload, indent=2, ensure_ascii=False), encoding='utf-8')
        generated_files.append(str(output_path))

    if not generated_files:
        findings.append(Finding(severity='fail', category='baseline', message='no scenario baseline generated from input report'))
        return TestResult(
            name='baseline-batch-generation',
            kind='analysis',
            status='fail',
            details={'input_json': str(input_json)},
            findings=findings,
        )

    findings.append(Finding(severity='info', category='baseline', message=f'generated {len(generated_files)} scenario baseline file(s)'))
    return TestResult(
        name='baseline-batch-generation',
        kind='analysis',
        status='pass',
        details={'input_json': str(input_json), 'output_dir': str(output_dir), 'generated_files': generated_files},
        findings=findings,
    )


def build_baseline_list_result(baseline_dir: str | Path) -> TestResult:
    entries = list_baseline_entries(baseline_dir)
    findings: list[Finding] = []
    status = 'pass'
    if not entries:
        status = 'skipped'
        findings.append(Finding(severity='info', category='baseline', message='no baseline file found'))
    else:
        findings.append(Finding(severity='info', category='baseline', message=f'found {len(entries)} baseline file(s)'))
    return TestResult(
        name='baseline-list',
        kind='analysis',
        status=status,
        details={'baseline_dir': str(baseline_dir), 'entries': entries},
        findings=findings,
    )


def delete_baseline_entry(baseline_dir: str | Path, scenario: str) -> TestResult:
    path = scenario_baseline_path(baseline_dir, scenario)
    if not path.exists():
        return TestResult(
            name='baseline-remove',
            kind='analysis',
            status='skipped',
            details={'scenario': scenario, 'path': str(path)},
            findings=[Finding(severity='info', category='baseline', message='baseline file not found')],
        )
    path.unlink()
    return TestResult(
        name='baseline-remove',
        kind='analysis',
        status='pass',
        details={'scenario': scenario, 'path': str(path)},
        findings=[Finding(severity='info', category='baseline', message='baseline file removed successfully')],
    )


def rebuild_baseline_from_latest_report(report_dir: str | Path, baseline_dir: str | Path, scenario: str) -> TestResult:
    latest = find_latest_run_report_for_scenario(report_dir, scenario)
    if not latest:
        return TestResult(
            name='baseline-rebuild',
            kind='analysis',
            status='fail',
            details={'scenario': scenario, 'report_dir': str(report_dir)},
            findings=[Finding(severity='fail', category='baseline', message='no run report found for scenario')],
        )
    output_path = scenario_baseline_path(baseline_dir, scenario)
    return create_baseline_from_report(latest['report'], output_path, scenario)


def rebuild_all_baselines_from_latest_reports(report_dir: str | Path, baseline_dir: str | Path) -> TestResult:
    history_by_scenario = collect_run_history(report_dir)
    generated_files: list[str] = []
    findings: list[Finding] = []
    rebuilt_from: dict[str, str] = {}

    for scenario in sorted(history_by_scenario):
        latest = history_by_scenario[scenario][-1]
        output_path = scenario_baseline_path(baseline_dir, scenario)
        result = create_baseline_from_report(latest['report'], output_path, scenario)
        if result.status == 'pass':
            generated_files.append(str(output_path))
            rebuilt_from[scenario] = latest['report']
        else:
            findings.extend(result.findings)

    if not generated_files:
        if not findings:
            findings.append(Finding(severity='fail', category='baseline', message='no scenario baseline rebuilt from latest reports'))
        return TestResult(
            name='baseline-rebuild-all',
            kind='analysis',
            status='fail',
            details={'report_dir': str(report_dir), 'baseline_dir': str(baseline_dir)},
            findings=findings,
        )

    findings.insert(0, Finding(severity='info', category='baseline', message=f'rebuilt {len(generated_files)} scenario baseline file(s)'))
    return TestResult(
        name='baseline-rebuild-all',
        kind='analysis',
        status='pass',
        details={
            'report_dir': str(report_dir),
            'baseline_dir': str(baseline_dir),
            'generated_files': generated_files,
            'rebuilt_from': rebuilt_from,
        },
        findings=findings,
    )


def build_dashboard_summary(
    report_dir: str | Path,
    baseline_dir: str | Path,
    thresholds: ThresholdConfig,
    scenario_filter: str | None = None,
    status_filter: str | None = None,
    cause_filter: str | None = None,
) -> dict[str, Any]:
    history_by_scenario = collect_run_history(report_dir)
    latest_by_scenario = {scenario: items[-1] for scenario, items in history_by_scenario.items() if items}
    baseline_entries = {entry['scenario']: entry for entry in list_baseline_entries(baseline_dir)}
    scenarios: list[dict[str, Any]] = []
    selected_scenarios = sorted(set(latest_by_scenario) | set(baseline_entries))
    if scenario_filter:
        filter_text = scenario_filter.lower()
        selected_scenarios = [item for item in selected_scenarios if filter_text in item.lower()]

    for scenario in selected_scenarios:
        latest = latest_by_scenario.get(scenario, {})
        history = history_by_scenario.get(scenario, [])
        baseline = baseline_entries.get(scenario, {})
        metrics = latest.get('metrics', {})
        baseline_metrics = baseline.get('metrics', {})
        regression_status = 'skipped'
        regression_findings: list[Finding] = []
        delta_pct: dict[str, float] = {}
        if metrics and baseline_metrics:
            regression_status, regression_findings, delta_pct = _build_regression_findings(metrics, baseline_metrics, thresholds)
        elif metrics and not baseline_metrics:
            regression_findings = [Finding(severity='info', category='dashboard', message='baseline missing for scenario')]
        elif baseline_metrics and not metrics:
            regression_findings = [Finding(severity='info', category='dashboard', message='latest run missing for scenario')]

        scenario_status = regression_status
        if scenario_status == 'skipped':
            scenario_status = latest.get('run_status', 'skipped') if latest else 'skipped'
        scenario_record = {
            'scenario': scenario,
            'status': scenario_status,
            'report': latest.get('report', ''),
            'generated_at': latest.get('generated_at', ''),
            'hostname': latest.get('hostname', ''),
            'history_count': len(history),
            'history': history[-5:],
            'baseline_path': baseline.get('path', ''),
            'baseline_created_at': baseline.get('created_at', ''),
            'metrics': metrics,
            'baseline_metrics': baseline_metrics,
            'delta_pct': delta_pct,
            'findings': [finding.__dict__ for finding in regression_findings],
            'risk_causes': [_risk_cause_label(str(finding.message)) for finding in regression_findings if getattr(finding, 'message', '')],
        }
        if status_filter and scenario_status != status_filter:
            continue
        if cause_filter and cause_filter not in scenario_record['risk_causes']:
            continue
        scenarios.append(scenario_record)

    overall_status = 'pass'
    for item in scenarios:
        status = item.get('status', 'skipped')
        if status == 'fail':
            overall_status = 'fail'
            break
        if status == 'warn' and overall_status != 'fail':
            overall_status = 'warn'

    scenarios.sort(
        key=lambda item: (
            _status_rank(str(item.get('status', 'skipped'))),
            str(item.get('generated_at', '')),
            str(item.get('scenario', '')),
        ),
        reverse=False,
    )
    scenarios.sort(key=lambda item: str(item.get('generated_at', '')), reverse=True)
    scenarios.sort(key=lambda item: _status_rank(str(item.get('status', 'skipped'))))

    risk_summary = {
        'fail_count': 0,
        'warn_count': 0,
        'items': [],
        'cause_clusters': [],
    }
    cause_map: dict[str, dict[str, Any]] = {}
    for item in scenarios:
        status = str(item.get('status', 'skipped'))
        if status == 'fail':
            risk_summary['fail_count'] += 1
        elif status == 'warn':
            risk_summary['warn_count'] += 1
        else:
            continue
        messages = [str(finding.get('message', '')) for finding in item.get('findings', []) if finding.get('message')]
        risk_summary['items'].append(
            {
                'scenario': item.get('scenario', ''),
                'status': status,
                'generated_at': item.get('generated_at', ''),
                'messages': messages,
            }
        )
        for message in messages:
            cause = _risk_cause_label(message)
            cluster = cause_map.setdefault(
                cause,
                {
                    'cause': cause,
                    'count': 0,
                    'fail_count': 0,
                    'warn_count': 0,
                    'scenarios': [],
                },
            )
            cluster['count'] += 1
            if status == 'fail':
                cluster['fail_count'] += 1
            elif status == 'warn':
                cluster['warn_count'] += 1
            scenario_name = str(item.get('scenario', ''))
            if scenario_name and scenario_name not in cluster['scenarios']:
                cluster['scenarios'].append(scenario_name)

    risk_summary['cause_clusters'] = sorted(
        cause_map.values(),
        key=lambda item: (
            -int(item.get('fail_count', 0)),
            -int(item.get('warn_count', 0)),
            -int(item.get('count', 0)),
            str(item.get('cause', '')),
        ),
    )

    return {
        'baseline_dir': str(baseline_dir),
        'report_dir': str(report_dir),
        'filters': {'scenario': scenario_filter or '', 'status': status_filter or '', 'cause': cause_filter or ''},
        'overall_status': overall_status if scenarios else 'skipped',
        'scenario_count': len(scenarios),
        'risk_summary': risk_summary,
        'scenarios': scenarios,
    }


def build_trend_analysis(
    input_paths: list[str | Path],
    baseline_path: str | None,
    thresholds: ThresholdConfig,
    baseline_dir: str | Path | None = None,
    scenario: str | None = None,
) -> TestResult:
    if not input_paths:
        return TestResult(
            name='trend-analysis',
            kind='analysis',
            status='fail',
            details={},
            findings=[Finding(severity='fail', category='trend', message='no input reports provided')],
        )

    history: list[dict[str, Any]] = []
    inferred_scenario = scenario or ''
    for item in input_paths:
        payload = _load_json(item)
        metrics = _extract_run_metrics(payload, scenario)
        if not metrics:
            continue
        result_scenario = extract_scenario_from_payload(payload, scenario)
        if not inferred_scenario and result_scenario:
            inferred_scenario = result_scenario
        history.append(
            {
                'report': str(item),
                'generated_at': payload.get('generated_at', ''),
                'hostname': payload.get('hostname', 'unknown'),
                'scenario': result_scenario,
                'metrics': metrics,
            }
        )

    if not history:
        return TestResult(
            name='trend-analysis',
            kind='analysis',
            status='fail',
            details={'input_reports': [str(item) for item in input_paths]},
            findings=[Finding(severity='fail', category='trend', message='no fio metrics found in provided reports')],
        )

    history.sort(key=lambda item: item.get('generated_at', ''))
    resolved_baseline_path = resolve_scenario_baseline(baseline_path, inferred_scenario, baseline_dir) if baseline_dir else baseline_path
    baseline_metrics: dict[str, float] = {}
    if resolved_baseline_path and Path(resolved_baseline_path).exists():
        baseline_metrics = _normalize_baseline_payload(_load_json(resolved_baseline_path))

    previous_metrics: dict[str, float] | None = None
    for item in history:
        metrics = item['metrics']
        vs_previous: dict[str, float] = {}
        if previous_metrics:
            for key, value in metrics.items():
                previous_value = previous_metrics.get(key)
                if isinstance(value, (int, float)) and previous_value:
                    vs_previous[key] = round(((value - previous_value) / previous_value) * 100, 2)
        item['delta_vs_previous_pct'] = vs_previous

        vs_baseline: dict[str, float] = {}
        for key, value in metrics.items():
            baseline_value = baseline_metrics.get(key)
            if isinstance(value, (int, float)) and baseline_value:
                vs_baseline[key] = round(((value - baseline_value) / baseline_value) * 100, 2)
        item['delta_vs_baseline_pct'] = vs_baseline
        previous_metrics = metrics

    latest = history[-1]
    findings: list[Finding] = []
    status = 'pass'
    if baseline_metrics:
        status, findings, _ = _build_regression_findings(latest['metrics'], baseline_metrics, thresholds)
    elif len(history) < 2:
        status = 'skipped'
        findings.append(Finding(severity='info', category='trend', message='need at least two metric reports or one baseline for trend analysis'))
    else:
        findings.append(Finding(severity='info', category='trend', message='trend generated without baseline comparison'))

    details = {
        'scenario': inferred_scenario,
        'baseline': resolved_baseline_path or '',
        'baseline_metrics': baseline_metrics,
        'history': history,
        'latest_metrics': latest['metrics'],
    }
    return TestResult(name='trend-analysis', kind='analysis', status=status, details=details, findings=findings)
