from __future__ import annotations

import argparse
import json
import platform
import socket
from pathlib import Path

from app.core.config import load_case_config, load_platform_config, load_threshold_config
from app.core.executor import SafeExecutor
from app.core.logger import setup_logger
from app.core.models import RunSummary
from app.core.models import TestResult
from app.modules.analyzer import (
    analyze_regression,
    build_baseline_list_result,
    build_dashboard_summary,
    build_trend_analysis,
    create_baseline_from_report,
    create_baselines_from_report,
    delete_baseline_entry,
    extract_scenario_from_payload,
    find_latest_run_report_for_scenario,
    list_scenarios_in_payload,
    rebuild_all_baselines_from_latest_reports,
    rebuild_baseline_from_latest_report,
    resolve_scenario_baseline,
    scenario_baseline_path,
)
from app.modules.collector_nvme import collect_nvme
from app.modules.collector_pcie import collect_pcie
from app.modules.collector_smart import collect_smart
from app.modules.discover import discover_environment, discover_nvme_inventory
from app.modules.fio_runner import build_fio_scenario_name, run_safe_fio
from app.modules.reporter import write_dashboard_html, write_html_report, write_json_report

ROOT = Path(__file__).resolve().parents[1]
PLATFORM_CONFIG_PATH = ROOT / 'configs' / 'platform.yaml'
THRESHOLDS_CONFIG_PATH = ROOT / 'configs' / 'thresholds.yaml'
REPORT_DIR = ROOT / 'reports'
BASELINE_DIR = REPORT_DIR / 'baselines'
DETAIL_DIR = REPORT_DIR / 'dashboard_details'
LOG_DIR = ROOT / 'logs'
TEMPLATE_DIR = ROOT / 'app' / 'templates'
logger = setup_logger(LOG_DIR)


def slugify_name(text: str) -> str:
    value = ''.join(ch.lower() if ch.isalnum() else '-' for ch in str(text))
    parts = [part for part in value.split('-') if part]
    return '-'.join(parts) or 'item'


def build_cause_dashboard_name(base_name: str, cause: str) -> str:
    return f'{base_name}_cause_{slugify_name(cause)}'


def attach_cause_filter_links(base_name: str, dashboard: dict) -> None:
    for cluster in dashboard.get('risk_summary', {}).get('cause_clusters', []):
        cause = str(cluster.get('cause', '')).strip()
        if not cause:
            continue
        linked_name = build_cause_dashboard_name(base_name, cause)
        cluster['filter_json'] = str(REPORT_DIR / f'{linked_name}.json')
        cluster['filter_html'] = str(REPORT_DIR / f'{linked_name}.html')


def build_summary(mode: str) -> RunSummary:
    return RunSummary(
        hostname=socket.gethostname(),
        platform=platform.platform(),
        mode=mode,
    )


def resolve_case_path(case: str) -> Path:
    case_path = Path(case)
    if case_path.is_absolute():
        return case_path
    return (ROOT / case_path).resolve()


def resolve_optional_path(path: str | None, base_dir: Path) -> str | None:
    if not path:
        return None
    candidate = Path(path)
    if candidate.is_absolute():
        return str(candidate)
    root_relative = (ROOT / candidate).resolve()
    if root_relative.exists():
        return str(root_relative)
    return str((base_dir / candidate).resolve())


def append_and_write_summary(summary: RunSummary, result: TestResult, stem: str) -> tuple[Path, Path]:
    summary.results.append(result)
    json_path = write_json_report(summary, REPORT_DIR / f'{stem}.json')
    html_path = write_html_report(summary, TEMPLATE_DIR, REPORT_DIR / f'{stem}.html')
    return json_path, html_path


def build_run_scenarios(case_config) -> list[dict]:
    scenarios = getattr(case_config, 'scenarios', []) or []
    if not scenarios:
        return [
            {
                'scenario_name': case_config.scenario_name,
                'target_mountpoint': case_config.target_mountpoint,
                'compare_with': case_config.compare_with,
                'fio': dict(case_config.fio),
            }
        ]

    built = []
    for item in scenarios:
        if not isinstance(item, dict):
            continue
        fio_config = dict(case_config.fio)
        if isinstance(item.get('fio'), dict):
            fio_config.update(item['fio'])
        built.append(
            {
                'scenario_name': item.get('scenario_name') or item.get('name') or case_config.scenario_name,
                'target_mountpoint': item.get('target_mountpoint') or case_config.target_mountpoint,
                'compare_with': item.get('compare_with') or case_config.compare_with,
                'fio': fio_config,
            }
        )
    return built


def command_discover() -> None:
    platform_config = load_platform_config(PLATFORM_CONFIG_PATH)
    executor = SafeExecutor(platform_config)
    summary = build_summary('discover')
    summary.results.append(discover_environment(executor))
    json_path = write_json_report(summary, REPORT_DIR / 'discover.json')
    html_path = write_html_report(summary, TEMPLATE_DIR, REPORT_DIR / 'discover.html')
    print(json.dumps({'json': str(json_path), 'html': str(html_path)}, indent=2, ensure_ascii=False))


def command_collect(case: str) -> None:
    platform_config = load_platform_config(PLATFORM_CONFIG_PATH)
    thresholds = load_threshold_config(THRESHOLDS_CONFIG_PATH)
    case_path = resolve_case_path(case)
    case_config = load_case_config(case_path)
    executor = SafeExecutor(platform_config)
    summary = build_summary('collect')
    inventory = discover_nvme_inventory(executor)
    should_use_inventory = case_config.auto_discover or not case_config.target_device or ('lspci' in case_config.commands and not case_config.target_file)

    if should_use_inventory:
        summary.results.append(inventory)
        devices = inventory.details.get('devices', [])
        for device in devices:
            controller = str(device.get('controller', ''))
            pci_address = str(device.get('pci_address', ''))
            if 'nvme' in case_config.commands and controller:
                summary.results.append(collect_nvme(executor, controller, thresholds, device))
            if 'smartctl' in case_config.commands and controller:
                summary.results.append(collect_smart(executor, controller, thresholds, device))
            if 'lspci' in case_config.commands and pci_address:
                summary.results.append(collect_pcie(executor, pci_address, device))
    else:
        if 'nvme' in case_config.commands and case_config.target_device:
            summary.results.append(collect_nvme(executor, case_config.target_device, thresholds))
        if 'smartctl' in case_config.commands and case_config.target_device:
            summary.results.append(collect_smart(executor, case_config.target_device, thresholds))
        if 'lspci' in case_config.commands and case_config.target_file:
            summary.results.append(collect_pcie(executor, case_config.target_file))

    report_name = f'{case_path.stem}.json'
    json_path = write_json_report(summary, REPORT_DIR / report_name)
    html_path = write_html_report(summary, TEMPLATE_DIR, REPORT_DIR / f'{case_path.stem}.html')
    print(json.dumps({'json': str(json_path), 'html': str(html_path)}, indent=2, ensure_ascii=False))


def command_run(case: str, dry_run: bool) -> None:
    platform_config = load_platform_config(PLATFORM_CONFIG_PATH)
    thresholds = load_threshold_config(THRESHOLDS_CONFIG_PATH)
    case_path = resolve_case_path(case)
    case_config = load_case_config(case_path)
    executor = SafeExecutor(platform_config)
    summary = build_summary('run')
    for item in build_run_scenarios(case_config):
        scenario_name = build_fio_scenario_name(item['fio'], item.get('scenario_name'))
        baseline_path = resolve_optional_path(item.get('compare_with'), case_path.parent)
        resolved_baseline_path = resolve_scenario_baseline(baseline_path, scenario_name, BASELINE_DIR)

        fio_result = run_safe_fio(
            executor=executor,
            platform_config=platform_config,
            fio_config=item['fio'],
            target_mountpoint=item.get('target_mountpoint') or '',
            scenario_name=item.get('scenario_name'),
            dry_run=dry_run,
        )
        fio_result.name = f'fio-safe-performance:{scenario_name}'
        summary.results.append(fio_result)

        regression = analyze_regression(fio_result, resolved_baseline_path, thresholds)
        regression.name = f'regression-analysis:{scenario_name}'
        summary.results.append(regression)

    report_name = f'{case_path.stem}.json'
    json_path = write_json_report(summary, REPORT_DIR / report_name)
    html_path = write_html_report(summary, TEMPLATE_DIR, REPORT_DIR / f'{case_path.stem}.html')
    print(json.dumps({'json': str(json_path), 'html': str(html_path)}, indent=2, ensure_ascii=False))


def command_report(input_json: str) -> None:
    payload = json.loads(Path(input_json).read_text(encoding='utf-8'))
    summary = RunSummary.from_dict(payload)
    html_path = write_html_report(summary, TEMPLATE_DIR, REPORT_DIR / f'{Path(input_json).stem}.html')
    print(str(html_path))


def command_baseline(input_json: str, output_json: str, scenario: str | None = None) -> None:
    input_path = resolve_case_path(input_json)
    output_path = resolve_case_path(output_json)
    summary = build_summary('baseline')
    result = create_baseline_from_report(input_path, output_path, scenario)
    json_path, html_path = append_and_write_summary(summary, result, f'{output_path.stem}_baseline_report')
    print(
        json.dumps(
            {'baseline_json': str(output_path), 'json': str(json_path), 'html': str(html_path)},
            indent=2,
            ensure_ascii=False,
        )
    )


def command_baseline_scenario(input_json: str, scenario: str | None = None) -> None:
    input_path = resolve_case_path(input_json)
    payload = json.loads(input_path.read_text(encoding='utf-8'))
    resolved_scenario = extract_scenario_from_payload(payload, scenario)
    if not resolved_scenario:
        print(json.dumps({'error': 'unable to infer scenario from input report'}, indent=2, ensure_ascii=False))
        return
    output_path = scenario_baseline_path(BASELINE_DIR, resolved_scenario)
    command_baseline(str(input_path), str(output_path), resolved_scenario)


def command_baseline_batch(input_json: str) -> None:
    input_path = resolve_case_path(input_json)
    summary = build_summary('baseline-batch')
    result = create_baselines_from_report(input_path, BASELINE_DIR)
    json_path, html_path = append_and_write_summary(summary, result, f'{input_path.stem}_baseline_batch_report')
    print(json.dumps({'json': str(json_path), 'html': str(html_path), 'baseline_dir': str(BASELINE_DIR)}, indent=2, ensure_ascii=False))


def command_baseline_list() -> None:
    summary = build_summary('baseline-list')
    result = build_baseline_list_result(BASELINE_DIR)
    json_path, html_path = append_and_write_summary(summary, result, 'baseline_list_report')
    print(json.dumps({'json': str(json_path), 'html': str(html_path)}, indent=2, ensure_ascii=False))


def command_baseline_remove(scenario: str) -> None:
    summary = build_summary('baseline-remove')
    result = delete_baseline_entry(BASELINE_DIR, scenario)
    json_path, html_path = append_and_write_summary(summary, result, f'{scenario}_baseline_remove_report')
    print(json.dumps({'json': str(json_path), 'html': str(html_path)}, indent=2, ensure_ascii=False))


def command_baseline_rebuild(scenario: str) -> None:
    summary = build_summary('baseline-rebuild')
    result = rebuild_baseline_from_latest_report(REPORT_DIR, BASELINE_DIR, scenario)
    json_path, html_path = append_and_write_summary(summary, result, f'{scenario}_baseline_rebuild_report')
    latest = find_latest_run_report_for_scenario(REPORT_DIR, scenario)
    print(
        json.dumps(
            {
                'json': str(json_path),
                'html': str(html_path),
                'latest_report': latest.get('report', '') if latest else '',
                'baseline_json': str(scenario_baseline_path(BASELINE_DIR, scenario)),
            },
            indent=2,
            ensure_ascii=False,
        )
    )


def command_baseline_rebuild_all() -> None:
    summary = build_summary('baseline-rebuild-all')
    result = rebuild_all_baselines_from_latest_reports(REPORT_DIR, BASELINE_DIR)
    json_path, html_path = append_and_write_summary(summary, result, 'baseline_rebuild_all_report')
    print(
        json.dumps(
            {
                'json': str(json_path),
                'html': str(html_path),
                'baseline_dir': str(BASELINE_DIR),
            },
            indent=2,
            ensure_ascii=False,
        )
    )


def find_latest_run_report() -> Path | None:
    latest_path: Path | None = None
    latest_generated_at = ''
    for path in sorted(REPORT_DIR.glob('*.json')):
        try:
            payload = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            continue
        if payload.get('mode') != 'run':
            continue
        generated_at = str(payload.get('generated_at', ''))
        if generated_at >= latest_generated_at:
            latest_generated_at = generated_at
            latest_path = path
    return latest_path


def command_baseline_latest(output_json: str | None) -> None:
    latest_report = find_latest_run_report()
    if latest_report is None:
        print(json.dumps({'error': 'no run report found under reports/'}, indent=2, ensure_ascii=False))
        return
    if output_json:
        command_baseline(str(latest_report), output_json)
        return
    payload = json.loads(latest_report.read_text(encoding='utf-8'))
    scenarios = list_scenarios_in_payload(payload)
    if len(scenarios) > 1:
        command_baseline_batch(str(latest_report))
        return
    scenario = extract_scenario_from_payload(payload)
    if not scenario:
        print(json.dumps({'error': 'unable to infer scenario from latest run report'}, indent=2, ensure_ascii=False))
        return
    output_path = scenario_baseline_path(BASELINE_DIR, scenario)
    command_baseline(str(latest_report), str(output_path), scenario)


def command_trend(input_json: list[str], baseline_json: str | None, name: str, scenario: str | None) -> None:
    thresholds = load_threshold_config(THRESHOLDS_CONFIG_PATH)
    summary = build_summary('trend')
    report_paths = [str(resolve_case_path(item)) for item in input_json]
    baseline_path = resolve_case_path(baseline_json) if baseline_json else None
    result = build_trend_analysis(report_paths, str(baseline_path) if baseline_path else None, thresholds, BASELINE_DIR, scenario)
    json_path, html_path = append_and_write_summary(summary, result, name)
    print(json.dumps({'json': str(json_path), 'html': str(html_path)}, indent=2, ensure_ascii=False))


def render_dashboard_bundle(
    name: str,
    dashboard: dict,
    thresholds,
    scenario: str | None,
    status: str | None,
    generate_cause_pages: bool,
    parent_dashboard_name: str | None = None,
    generate_filter_pages: bool = True,
) -> tuple[Path, Path]:
    navigation = dashboard.setdefault('navigation', {})
    if parent_dashboard_name:
        navigation['back_to_overview_html'] = str(REPORT_DIR / f'{parent_dashboard_name}.html')
        navigation['back_to_overview_json'] = str(REPORT_DIR / f'{parent_dashboard_name}.json')

    detail_links: dict[str, dict[str, str]] = {}

    for item in dashboard.get('scenarios', []):
        history = item.get('history', [])
        report_paths = [entry.get('report', '') for entry in history if entry.get('report')]
        if not report_paths:
            continue
        detail_result = build_trend_analysis(
            report_paths,
            item.get('baseline_path') or None,
            thresholds,
            BASELINE_DIR,
            item.get('scenario') or None,
        )
        detail_result.details['dashboard_back_link'] = f'../{name}.html'
        detail_summary = build_summary('dashboard-detail')
        detail_summary.results.append(detail_result)
        scenario_name = str(item.get('scenario', 'scenario'))
        dashboard_name = name.replace(' ', '_')
        detail_stem = f'{dashboard_name}_{scenario_name}_detail'
        detail_json = write_json_report(detail_summary, DETAIL_DIR / f'{detail_stem}.json')
        detail_html = write_html_report(detail_summary, TEMPLATE_DIR, DETAIL_DIR / f'{detail_stem}.html')
        item['detail_json'] = str(detail_json)
        item['detail_html'] = str(detail_html)
        detail_links[scenario_name] = {
            'detail_json': str(detail_json),
            'detail_html': str(detail_html),
        }

    for item in dashboard.get('risk_summary', {}).get('items', []):
        links = detail_links.get(str(item.get('scenario', '')), {})
        item.update(links)

    if generate_filter_pages:
        clear_filters = []
        current_scenario = scenario.strip() if isinstance(scenario, str) and scenario.strip() else None
        current_status = status.strip() if isinstance(status, str) and status.strip() else None
        current_cause = dashboard.get('filters', {}).get('cause', '')
        current_cause = current_cause.strip() if isinstance(current_cause, str) and current_cause.strip() else None
        filter_variants = [
            ('scenario', current_scenario, None, current_status, current_cause),
            ('status', current_status, current_scenario, None, current_cause),
            ('cause', current_cause, current_scenario, current_status, None),
        ]
        for filter_name, active_value, next_scenario, next_status, next_cause in filter_variants:
            if not active_value:
                continue
            if filter_name == 'cause' and parent_dashboard_name and not next_scenario and not next_status:
                clear_json_path = REPORT_DIR / f'{parent_dashboard_name}.json'
                clear_html_path = REPORT_DIR / f'{parent_dashboard_name}.html'
            else:
                clear_name = f'{name}_clear_{filter_name}'
                clear_dashboard = build_dashboard_summary(
                    REPORT_DIR,
                    BASELINE_DIR,
                    thresholds,
                    next_scenario,
                    next_status,
                    next_cause,
                )
                clear_json_path, clear_html_path = render_dashboard_bundle(
                    clear_name,
                    clear_dashboard,
                    thresholds,
                    next_scenario,
                    next_status,
                    generate_cause_pages=False,
                    parent_dashboard_name=parent_dashboard_name,
                    generate_filter_pages=True,
                )
            clear_filters.append(
                {
                    'filter': filter_name,
                    'value': active_value,
                    'json': str(clear_json_path),
                    'html': str(clear_html_path),
                }
            )
        if clear_filters:
            navigation['clear_filters'] = clear_filters

    if generate_cause_pages:
        attach_cause_filter_links(name, dashboard)
        for cluster in dashboard.get('risk_summary', {}).get('cause_clusters', []):
            cause = str(cluster.get('cause', '')).strip()
            if not cause:
                continue
            filtered_name = build_cause_dashboard_name(name, cause)
            filtered_dashboard = build_dashboard_summary(REPORT_DIR, BASELINE_DIR, thresholds, scenario, status, cause)
            attach_cause_filter_links(name, filtered_dashboard)
            filtered_json_path, filtered_html_path = render_dashboard_bundle(
                filtered_name,
                filtered_dashboard,
                thresholds,
                scenario,
                status,
                generate_cause_pages=False,
                parent_dashboard_name=name,
                generate_filter_pages=generate_filter_pages,
            )
            cluster['filter_json'] = str(filtered_json_path)
            cluster['filter_html'] = str(filtered_html_path)

    json_path = REPORT_DIR / f'{name}.json'
    html_path = REPORT_DIR / f'{name}.html'
    json_path.write_text(json.dumps(dashboard, indent=2, ensure_ascii=False), encoding='utf-8')
    write_dashboard_html(dashboard, html_path)
    return json_path, html_path


def command_dashboard(name: str, scenario: str | None, status: str | None, cause: str | None) -> None:
    thresholds = load_threshold_config(THRESHOLDS_CONFIG_PATH)
    dashboard = build_dashboard_summary(REPORT_DIR, BASELINE_DIR, thresholds, scenario, status, cause)
    json_path, html_path = render_dashboard_bundle(name, dashboard, thresholds, scenario, status, generate_cause_pages=not cause)
    print(json.dumps({'json': str(json_path), 'html': str(html_path)}, indent=2, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='Safe PCIe/NVMe SSD automated test and diagnostics platform')
    subparsers = parser.add_subparsers(dest='command', required=True)

    subparsers.add_parser('discover', help='Discover local environment and block devices')

    collect_parser = subparsers.add_parser('collect', help='Run read-only collection case')
    collect_parser.add_argument('--case', required=True, help='Path to a collect case yaml')

    run_parser = subparsers.add_parser('run', help='Run safe fio case')
    run_parser.add_argument('--case', required=True, help='Path to a run case yaml')
    run_parser.add_argument('--dry-run', dest='dry_run', action='store_true', default=True, help='Preview fio command only')
    run_parser.add_argument('--execute', dest='dry_run', action='store_false', help='Execute fio after safety checks')

    report_parser = subparsers.add_parser('report', help='Render HTML report from existing JSON')
    report_parser.add_argument('--input-json', required=True, help='Existing JSON report path')

    baseline_parser = subparsers.add_parser('baseline', help='Generate baseline metrics from an existing run report')
    baseline_parser.add_argument('--input-json', required=True, help='Input run report path')
    baseline_parser.add_argument('--output-json', required=True, help='Output baseline json path')
    baseline_parser.add_argument('--scenario', help='Optional scenario name for multi-scenario reports')

    baseline_scenario_parser = subparsers.add_parser('baseline-scenario', help='Generate scenario baseline under reports/baselines')
    baseline_scenario_parser.add_argument('--input-json', required=True, help='Input run report path')
    baseline_scenario_parser.add_argument('--scenario', help='Optional scenario name for multi-scenario reports')

    baseline_batch_parser = subparsers.add_parser('baseline-batch', help='Generate all scenario baselines from one run report')
    baseline_batch_parser.add_argument('--input-json', required=True, help='Input run report path')

    subparsers.add_parser('baseline-list', help='List scenario baselines under reports/baselines')

    baseline_remove_parser = subparsers.add_parser('baseline-remove', help='Remove one scenario baseline')
    baseline_remove_parser.add_argument('--scenario', required=True, help='Scenario name to remove')

    baseline_rebuild_parser = subparsers.add_parser('baseline-rebuild', help='Rebuild one scenario baseline from the latest run report')
    baseline_rebuild_parser.add_argument('--scenario', required=True, help='Scenario name to rebuild')

    subparsers.add_parser('baseline-rebuild-all', help='Rebuild all scenario baselines from each scenario latest run report')

    baseline_latest_parser = subparsers.add_parser('baseline-latest', help='Generate baseline from the latest run report')
    baseline_latest_parser.add_argument('--output-json', help='Optional output baseline json path')

    trend_parser = subparsers.add_parser('trend', help='Build trend analysis from multiple run reports')
    trend_parser.add_argument('--input-json', nargs='+', required=True, help='Input run report paths')
    trend_parser.add_argument('--baseline-json', help='Optional baseline json path')
    trend_parser.add_argument('--name', default='trend_report', help='Output report stem name')
    trend_parser.add_argument('--scenario', help='Optional scenario name for multi-scenario reports')

    dashboard_parser = subparsers.add_parser('dashboard', help='Generate scenario overview dashboard')
    dashboard_parser.add_argument('--name', default='scenario_dashboard', help='Output dashboard stem name')
    dashboard_parser.add_argument('--scenario', help='Optional scenario substring filter')
    dashboard_parser.add_argument('--status', choices=['pass', 'warn', 'fail', 'skipped'], help='Optional status filter')
    dashboard_parser.add_argument('--cause', help='Optional risk cause filter')
    return parser


def main() -> None:
    args = build_parser().parse_args()
    if args.command == 'discover':
        command_discover()
    elif args.command == 'collect':
        command_collect(args.case)
    elif args.command == 'run':
        command_run(args.case, args.dry_run)
    elif args.command == 'report':
        command_report(args.input_json)
    elif args.command == 'baseline':
        command_baseline(args.input_json, args.output_json, args.scenario)
    elif args.command == 'baseline-scenario':
        command_baseline_scenario(args.input_json, args.scenario)
    elif args.command == 'baseline-batch':
        command_baseline_batch(args.input_json)
    elif args.command == 'baseline-list':
        command_baseline_list()
    elif args.command == 'baseline-remove':
        command_baseline_remove(args.scenario)
    elif args.command == 'baseline-rebuild':
        command_baseline_rebuild(args.scenario)
    elif args.command == 'baseline-rebuild-all':
        command_baseline_rebuild_all()
    elif args.command == 'baseline-latest':
        command_baseline_latest(args.output_json)
    elif args.command == 'trend':
        command_trend(args.input_json, args.baseline_json, args.name, args.scenario)
    elif args.command == 'dashboard':
        command_dashboard(args.name, args.scenario, args.status, args.cause)


if __name__ == '__main__':
    main()
