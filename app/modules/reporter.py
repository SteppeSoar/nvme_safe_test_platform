from __future__ import annotations

import json
from html import escape
from pathlib import Path
from typing import Any

from app.core.models import RunSummary


def write_json_report(summary: RunSummary, output_path: str | Path) -> Path:
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(summary.to_dict(), indent=2, ensure_ascii=False), encoding='utf-8')
    return output


def _choose_dashboard_metric(history: list[dict[str, Any]]) -> tuple[str, str, str]:
    candidates = [
        ('read_iops', 'Read IOPS', '#2563eb'),
        ('write_iops', 'Write IOPS', '#059669'),
        ('read_bw_bytes', 'Read BW', '#7c3aed'),
        ('write_bw_bytes', 'Write BW', '#ea580c'),
        ('read_lat_ns_mean', 'Read Lat', '#dc2626'),
        ('write_lat_ns_mean', 'Write Lat', '#0891b2'),
    ]
    for key, label, color in candidates:
        if any(isinstance(item.get('metrics', {}).get(key), (int, float)) for item in history):
            return key, label, color
    return '', '', '#2563eb'


def _render_sparkline(history: list[dict[str, Any]], metric_key: str, color: str) -> str:
    if not metric_key:
        return ''
    points: list[float] = []
    for item in history:
        value = item.get('metrics', {}).get(metric_key)
        if isinstance(value, (int, float)):
            points.append(float(value))
    if len(points) < 2:
        return ''

    width = 220
    height = 56
    padding = 6
    min_value = min(points)
    max_value = max(points)
    spread = max_value - min_value or 1.0
    step_x = (width - padding * 2) / max(len(points) - 1, 1)
    polyline_points = []
    for index, value in enumerate(points):
        x = padding + index * step_x
        y = height - padding - ((value - min_value) / spread) * (height - padding * 2)
        polyline_points.append(f'{x:.2f},{y:.2f}')
    return f"""
    <div class="sparkline-wrap">
      <svg viewBox="0 0 {width} {height}" class="sparkline" role="img" aria-label="{escape(metric_key)} sparkline">
        <polyline fill="none" stroke="{color}" stroke-width="2" points="{' '.join(polyline_points)}"></polyline>
      </svg>
    </div>
"""


def _slugify_anchor(text: str) -> str:
    value = ''.join(ch.lower() if ch.isalnum() else '-' for ch in str(text))
    parts = [part for part in value.split('-') if part]
    return '-'.join(parts) or 'item'


def _risk_cause_label(message: str) -> str:
    text = str(message).strip()
    if not text:
        return 'unknown'
    for marker in (' dropped ', ' increased '):
        if marker in text:
            return text.split(marker, 1)[0].strip()
    return text


def _split_risk_message(message: str) -> tuple[str, str, str]:
    text = str(message).strip()
    if not text:
        return '', '', ''
    for marker, label in ((' dropped ', 'Dropped'), (' increased ', 'Increased')):
        if marker in text:
            cause, remainder = text.split(marker, 1)
            return cause.strip(), label, remainder.strip()
    return text, '', ''


def _build_risk_message_title(cause: str, direction: str, value: str, fallback: str) -> str:
    parts = [part for part in (cause, direction, value) if part]
    if parts:
        return ' | '.join(parts)
    return fallback


def _build_top_cause_trend_badge(history_counts: list[int]) -> tuple[str, str, str, str, int]:
    peak_history_count = max(history_counts, default=0)
    if any(count > 1 for count in history_counts):
        return (
            'persistent',
            '↺',
            '续',
            f'At least one affected scenario already has historical points in dashboard history (max history points: {peak_history_count})',
            peak_history_count,
        )
    return (
        'new',
        '◎',
        '新',
        f'Affected scenarios only appear in the latest available dashboard point (max history points: {peak_history_count})',
        peak_history_count,
    )


def _render_risk_message(message: str, cause_href_map: dict[str, str], anchor_id: str = '') -> str:
    cause, direction, value = _split_risk_message(message)
    if not cause:
        return ''
    cause_href = cause_href_map.get(cause, '')
    cause_chip = escape(cause)
    title_text = escape(_build_risk_message_title(cause, direction, value, str(message).strip()))
    if cause_href:
        cause_chip = (
            f'<a class="message-cause-link" href="{cause_href}" '
            f'title="Jump to cause: {escape(cause)}">{escape(cause)}</a>'
        )
    event_class = 'message-event'
    value_class = 'message-chip-value'
    icon_html = ''
    chips = [f'<span class="message-chip message-chip-cause">{cause_chip}</span>']
    if direction:
        if direction == 'Dropped':
            direction_class = 'message-chip-down'
            event_class += ' message-event-down'
            value_class += ' message-chip-value-down'
            icon_html = '<span class="message-icon message-icon-down" aria-hidden="true">&darr;</span>'
        else:
            direction_class = 'message-chip-up'
            event_class += ' message-event-up'
            value_class += ' message-chip-value-up'
            icon_html = '<span class="message-icon message-icon-up" aria-hidden="true">&uarr;</span>'
        chips.append(f'<span class="message-chip {direction_class}">{escape(direction)}</span>')
    if value:
        chips.append(f'<span class="message-chip {value_class}">{escape(value)}</span>')
    anchor_attr = f' id="{escape(anchor_id)}"' if anchor_id else ''
    return f'<span class="{event_class}"{anchor_attr} title="{title_text}">{icon_html}{"".join(chips)}</span>'


def write_dashboard_html(dashboard: dict[str, Any], output_path: str | Path) -> Path:
    output = Path(output_path)
    filters = dashboard.get('filters', {})
    navigation = dashboard.get('navigation', {})
    risk_summary = dashboard.get('risk_summary', {})
    current_cause = str(filters.get('cause', '')).strip()
    cause_href_map: dict[str, str] = {}
    scenario_nav_map: dict[str, dict[str, str]] = {}
    clear_filter_links: dict[str, str] = {}
    for item in dashboard.get('scenarios', []):
        scenario_name = str(item.get('scenario', '')).strip()
        if not scenario_name:
            continue
        card_anchor = f'#scenario-card-{_slugify_anchor(scenario_name)}'
        detail_html = str(item.get('detail_html', '')).strip()
        detail_href = ''
        if detail_html:
            detail_href = escape(Path(detail_html).relative_to(output.parent).as_posix() + '#trend-analysis-charts')
        scenario_nav_map[scenario_name] = {
            'card_href': escape(card_anchor),
            'detail_href': detail_href,
            'history_count': str(item.get('history_count', 0)),
        }
    for item in navigation.get('clear_filters', []):
        filter_name = str(item.get('filter', '')).strip()
        clear_html = str(item.get('html', '')).strip()
        if filter_name and clear_html:
            clear_filter_links[filter_name] = escape(Path(clear_html).relative_to(output.parent).as_posix())
    filter_pills = []
    for label, key in (('Scenario', 'scenario'), ('Status', 'status'), ('Cause', 'cause')):
        value = str(filters.get(key, '')).strip()
        if value:
            clear_href = clear_filter_links.get(key, '')
            clear_link = f' <a href="{clear_href}">clear</a>' if clear_href else ''
            filter_pills.append(f'<span class="filter-pill">{escape(label)}: {escape(value)}{clear_link}</span>')
    navigation_links = []
    back_to_overview_html = str(navigation.get('back_to_overview_html', '')).strip()
    back_to_overview_json = str(navigation.get('back_to_overview_json', '')).strip()
    if back_to_overview_html:
        href = escape(Path(back_to_overview_html).relative_to(output.parent).as_posix())
        navigation_links.append(f'<a href="{href}">Back To Overview</a>')
    if back_to_overview_json:
        href = escape(Path(back_to_overview_json).relative_to(output.parent).as_posix())
        navigation_links.append(f'<a href="{href}">Overview JSON</a>')
    fail_spotlight_items = []
    cause_cluster_items = []
    has_risk_messages = False
    first_direction_anchor = {
        'Dropped': '#risk-summary-section',
        'Increased': '#risk-summary-section',
    }
    for cluster in risk_summary.get('cause_clusters', []):
        links = []
        scenario_names = [str(scenario) for scenario in cluster.get('scenarios', [])]
        for scenario in scenario_names:
            anchor = f'#scenario-card-{_slugify_anchor(str(scenario))}'
            links.append(f'<a href="{escape(anchor)}">{escape(str(scenario))}</a>')
        scenario_count = len(scenario_names)
        scenario_label = 'scenario' if scenario_count == 1 else 'scenarios'
        scenario_summary = f'<span class="scenario-scope-badge">{scenario_count} {scenario_label}</span>'
        scenario_cell = scenario_summary
        if links:
            scenario_cell += ' ' + ' | '.join(links)
        cause_value = str(cluster.get('cause', 'unknown')).strip()
        cause_text = escape(cause_value)
        cause_anchor_id = f'cause-row-{_slugify_anchor(cause_value)}'
        filter_html = cluster.get('filter_html', '')
        is_current_cause = bool(current_cause and cause_value == current_cause)
        if filter_html:
            cause_href_map[cause_value] = escape(
                Path(filter_html).relative_to(output.parent).as_posix() + f'#{cause_anchor_id}'
            )
        else:
            cause_href_map[cause_value] = f'#{escape(cause_anchor_id)}'
        fail_count = int(cluster.get('fail_count', 0) or 0)
        warn_count = int(cluster.get('warn_count', 0) or 0)
        risk_level = 'fail' if fail_count > 0 else 'warn' if warn_count > 0 else 'neutral'
        if is_current_cause:
            cause_cell = (
                f'<span class="cause-current">{cause_text}</span> '
                f'<span class="cause-current-badge">Current</span> '
                f'<span class="cause-risk-badge cause-risk-{risk_level}">Risk: {risk_level.upper()}</span>'
            )
        elif filter_html:
            cause_href = escape(Path(filter_html).relative_to(output.parent).as_posix())
            cause_cell = f'<a href="{cause_href}">{cause_text}</a>'
        else:
            cause_cell = cause_text
        fail_cell = str(fail_count)
        warn_cell = str(warn_count)
        if is_current_cause:
            fail_cell = f'<span class="cause-metric cause-metric-fail">{fail_count}</span>'
            warn_cell = f'<span class="cause-metric cause-metric-warn">{warn_count}</span>'
        row_class = ' class="cause-row-active"' if is_current_cause else ''
        cause_cluster_items.append(
            f"""
    <tr{row_class} id="{escape(cause_anchor_id)}">
      <td>{cause_cell}</td>
      <td>{cluster.get('count', 0)}</td>
      <td>{fail_cell}</td>
      <td>{warn_cell}</td>
      <td>{scenario_cell}</td>
    </tr>
"""
        )
    top_cause_html = ''
    if risk_summary.get('cause_clusters'):
        top_cluster = risk_summary['cause_clusters'][0]
        top_risk_links = []
        for index, cluster in enumerate(risk_summary.get('cause_clusters', [])[:3], start=1):
            quick_cause = str(cluster.get('cause', 'unknown')).strip() or 'unknown'
            quick_fail_count = int(cluster.get('fail_count', 0) or 0)
            quick_warn_count = int(cluster.get('warn_count', 0) or 0)
            quick_scenarios = [str(scenario) for scenario in cluster.get('scenarios', [])]
            quick_scenario_count = len(quick_scenarios)
            quick_scenario_label = 'scenario' if quick_scenario_count == 1 else 'scenarios'
            quick_scenario_summary = ', '.join(quick_scenarios[:3])
            if len(quick_scenarios) > 3:
                quick_scenario_summary += ', ...'
            quick_risk_level = 'fail' if quick_fail_count > 0 else 'warn' if quick_warn_count > 0 else 'neutral'
            quick_href = cause_href_map.get(quick_cause, f'#cause-row-{_slugify_anchor(quick_cause)}')
            current_class = ' top-risk-link-current' if current_cause == quick_cause else ''
            current_text = ' Current' if current_cause == quick_cause else ''
            quick_switch_hint = ''
            if current_cause:
                if current_cause == quick_cause:
                    quick_switch_hint = '<span class="top-risk-switch top-risk-switch-current">Current View</span>'
                else:
                    quick_switch_hint = '<span class="top-risk-switch">Switch</span>'
                    current_class += ' top-risk-link-switchable'
            quick_title = (
                f'Top {index}: {quick_cause} | '
                f'{quick_scenario_count} {quick_scenario_label}'
                + (f' | {quick_scenario_summary}' if quick_scenario_summary else '')
            )
            quick_title += f' | Fail {quick_fail_count} Warn {quick_warn_count}'
            if current_cause:
                if current_cause == quick_cause:
                    quick_title += ' | Current filtered cause'
                else:
                    quick_title += f' | Switch from {current_cause}'
            top_risk_links.append(
                '<a class="top-risk-link'
                f' top-risk-{quick_risk_level}{current_class}" href="{quick_href}"'
                f' title="{escape(quick_title)}">'
                f'<span class="top-risk-rank">#{index}</span>'
                f'<span class="top-risk-name">{escape(quick_cause)}</span>'
                f'<span class="top-risk-count">F:{quick_fail_count} W:{quick_warn_count}</span>'
                f'<span class="top-risk-scenarios">{quick_scenario_count}S</span>'
                f'{quick_switch_hint}'
                f'{f"<span class=\"top-risk-current\">{current_text.strip()}</span>" if current_text else ""}'
                '</a>'
            )
        top_cause = str(top_cluster.get('cause', 'unknown')).strip() or 'unknown'
        top_fail_count = int(top_cluster.get('fail_count', 0) or 0)
        top_warn_count = int(top_cluster.get('warn_count', 0) or 0)
        top_count = int(top_cluster.get('count', 0) or 0)
        top_scenarios = [str(scenario) for scenario in top_cluster.get('scenarios', [])]
        top_scenario_count = len(top_scenarios)
        top_risk_level = 'fail' if top_fail_count > 0 else 'warn' if top_warn_count > 0 else 'neutral'
        top_cause_href = cause_href_map.get(top_cause, f'#cause-row-{_slugify_anchor(top_cause)}')
        top_cause_link = (
            f'<a class="top-cause-link" href="{top_cause_href}">{escape(top_cause)}</a>'
        )
        current_badge = ' <span class="cause-current-badge">Current</span>' if current_cause == top_cause else ''
        top_scenario_label = 'scenario' if top_scenario_count == 1 else 'scenarios'
        top_history_counts = [
            int(str(scenario_nav_map.get(scenario, {}).get('history_count', '0') or '0'))
            for scenario in top_scenarios
        ]
        trend_class, trend_icon, trend_short_label, trend_title, trend_history_points = _build_top_cause_trend_badge(top_history_counts)
        top_trend_badge = (
            f'<span class="top-cause-trend top-cause-trend-{trend_class}" title="{escape(trend_title)}">'
            f'<span class="top-cause-trend-icon" aria-hidden="true">{escape(trend_icon)}</span>'
            f'<span class="top-cause-trend-short">{escape(trend_short_label)}</span>'
            '</span>'
            f'<span class="top-cause-trend-meta" title="{escape(trend_title)}">历史点数 {trend_history_points}</span>'
        )
        top_trend_legend_html = (
            '<div class="top-cause-trend-legend" aria-label="Trend legend">'
            '<span class="top-cause-trend-legend-label">Trend</span>'
            '<span class="top-cause-trend top-cause-trend-new" title="New risk in the latest point">'
            '<span class="top-cause-trend-icon" aria-hidden="true">◎</span>'
            '<span class="top-cause-trend-short">新</span>'
            '</span>'
            '<span class="top-cause-trend top-cause-trend-persistent" title="Persistent risk across history">'
            '<span class="top-cause-trend-icon" aria-hidden="true">↺</span>'
            '<span class="top-cause-trend-short">续</span>'
            '</span>'
            '</div>'
        )
        top_scenario_links = []
        visible_top_scenarios = top_scenarios[:3]
        hidden_top_scenarios = top_scenarios[3:]
        for scenario in visible_top_scenarios:
            scenario_nav = scenario_nav_map.get(scenario, {})
            scenario_anchor = scenario_nav.get('card_href', f'#scenario-card-{_slugify_anchor(scenario)}')
            detail_href = scenario_nav.get('detail_href', '')
            detail_link_html = (
                f'<a class="top-cause-scenario-action" href="{detail_href}">Detail</a>' if detail_href else ''
            )
            top_scenario_links.append(
                '<span class="top-cause-scenario-item">'
                f'<a class="top-cause-scenario-link" href="{scenario_anchor}">{escape(scenario)}</a>'
                f'{detail_link_html}'
                '</span>'
            )
        hidden_scenarios_html = ''
        if hidden_top_scenarios:
            hidden_title = ', '.join(hidden_top_scenarios)
            hidden_count = len(hidden_top_scenarios)
            hidden_scenario_links = []
            for scenario in hidden_top_scenarios:
                scenario_nav = scenario_nav_map.get(scenario, {})
                scenario_anchor = scenario_nav.get('card_href', f'#scenario-card-{_slugify_anchor(scenario)}')
                detail_href = scenario_nav.get('detail_href', '')
                detail_link_html = (
                    f'<a class="top-cause-scenario-action" href="{detail_href}">Detail</a>' if detail_href else ''
                )
                hidden_scenario_links.append(
                    '<span class="top-cause-scenario-item">'
                    f'<a class="top-cause-scenario-link" href="{scenario_anchor}">{escape(scenario)}</a>'
                    f'{detail_link_html}'
                    '</span>'
                )
            hidden_scenarios_html = (
                '<details class="top-cause-scenarios-more-wrap">'
                f'<summary class="top-cause-scenarios-more" title="More affected scenarios: {escape(hidden_title)}">'
                f'<span class="top-cause-scenarios-more-label">+{hidden_count} more</span>'
                '<span class="top-cause-scenarios-more-arrow top-cause-scenarios-more-arrow-collapsed" aria-hidden="true">&darr;</span>'
                '<span class="top-cause-scenarios-more-arrow top-cause-scenarios-more-arrow-open" aria-hidden="true">&uarr;</span>'
                '<span class="top-cause-scenarios-more-state top-cause-scenarios-more-state-collapsed">Expand</span>'
                '<span class="top-cause-scenarios-more-state top-cause-scenarios-more-state-open">Collapse</span>'
                '</summary>'
                f'<div class="top-cause-scenarios-extra">{"".join(hidden_scenario_links)}</div>'
                '</details>'
            )
        top_cause_scenarios_html = ''
        if top_scenario_links:
            top_cause_scenarios_html = (
                '<div class="top-cause-scenarios">'
                '<span class="top-cause-scenarios-label">Affected Scenarios</span>'
                f'{"".join(top_scenario_links)}'
                f'{hidden_scenarios_html}'
                '</div>'
            )
        top_risks_hint_html = ''
        if current_cause:
            top_risks_hint_html = '<span class="top-risks-hint">Switch Cause: keeps current scenario/status filters</span>'
        top_cause_html = (
            '<div class="top-cause-card">'
            '<div class="top-cause-title">Top Cause</div>'
            '<div class="top-cause-main">'
            f'<span class="top-cause-name">{top_cause_link}</span>{current_badge}'
            f'<span class="cause-risk-badge cause-risk-{top_risk_level}">Risk: {top_risk_level.upper()}</span>'
            f'{top_trend_badge}'
            '</div>'
            f'{top_trend_legend_html}'
            '<div class="top-cause-meta">'
            f'<span class="top-cause-stat">Count: {top_count}</span>'
            f'<span class="top-cause-stat">Fail: {top_fail_count}</span>'
            f'<span class="top-cause-stat">Warn: {top_warn_count}</span>'
            f'<span class="top-cause-stat">Scenarios: {top_scenario_count} {top_scenario_label}</span>'
            '<a class="top-cause-jump" href="#risk-causes-section">View Risk Causes</a>'
            '</div>'
            f'{top_cause_scenarios_html}'
            '<div class="top-risks-strip">'
            '<span class="top-risks-label">Top Risks</span>'
            f'{top_risks_hint_html}'
            f'{"".join(top_risk_links)}'
            '</div>'
            '</div>'
        )
    risk_items = []
    for item in risk_summary.get('items', []):
        detail_html = item.get('detail_html', '')
        scenario_text = escape(str(item.get('scenario', '')))
        anchor_suffix = '#trend-analysis-charts'
        card_anchor = f'#scenario-card-{_slugify_anchor(str(item.get("scenario", "")))}'
        if detail_html:
            scenario_href = escape(Path(detail_html).relative_to(output.parent).as_posix() + anchor_suffix)
            scenario_cell = f'<a href="{scenario_href}">{scenario_text}</a> <a href="{escape(card_anchor)}">Card</a>'
        else:
            scenario_cell = f'{scenario_text} <a href="{escape(card_anchor)}">Card</a>'
        rendered_messages = []
        spotlight_messages = []
        for message in item.get('messages', []):
            if not str(message).strip():
                continue
            _, direction, _ = _split_risk_message(message)
            anchor_id = ''
            if direction and first_direction_anchor.get(direction) == '#risk-summary-section':
                anchor_id = f'risk-example-{direction.lower()}'
                first_direction_anchor[direction] = f'#{anchor_id}'
            rendered_messages.append(_render_risk_message(message, cause_href_map, anchor_id))
            spotlight_messages.append(_render_risk_message(message, cause_href_map))
        if rendered_messages:
            has_risk_messages = True
        if item.get('status') == 'fail':
            fail_spotlight_items.append(
                f"""
    <div class="spotlight-item">
      <div class="spotlight-title">{scenario_cell}</div>
      <div><strong>Generated:</strong> {escape(str(item.get('generated_at', '')))}</div>
      <div><strong>Messages:</strong> <span class="message-list">{''.join(spotlight_messages)}</span></div>
    </div>
"""
            )
        risk_items.append(
            f"""
      <tr>
        <td>{scenario_cell}</td>
        <td><span class="status-{escape(str(item.get('status', 'skipped')))}">{escape(str(item.get('status', 'skipped')))}</span></td>
        <td>{escape(str(item.get('generated_at', '')))}</td>
        <td><span class="message-list">{''.join(rendered_messages)}</span></td>
      </tr>
"""
        )
    cards = []
    for item in dashboard.get('scenarios', []):
        findings = escape(json.dumps(item.get('findings', []), ensure_ascii=False))
        metrics = escape(json.dumps(item.get('metrics', {}), ensure_ascii=False))
        baseline_metrics = escape(json.dumps(item.get('baseline_metrics', {}), ensure_ascii=False))
        deltas = escape(json.dumps(item.get('delta_pct', {}), ensure_ascii=False))
        history = item.get('history', [])
        metric_key, metric_label, metric_color = _choose_dashboard_metric(history)
        sparkline = _render_sparkline(history, metric_key, metric_color)
        detail_html = item.get('detail_html', '')
        detail_json = item.get('detail_json', '')
        detail_html_href = ''
        detail_json_href = ''
        anchor_suffix = '#trend-analysis-charts'
        if detail_html:
            detail_html_href = escape(Path(detail_html).relative_to(output.parent).as_posix() + anchor_suffix)
        if detail_json:
            detail_json_href = escape(Path(detail_json).relative_to(output.parent).as_posix())
        card_class = 'scenario-card'
        if item.get('status') == 'fail':
            card_class += ' scenario-card-fail'
        elif item.get('status') == 'warn':
            card_class += ' scenario-card-warn'
        card_anchor_id = f'scenario-card-{_slugify_anchor(str(item.get("scenario", "")))}'
        cards.append(
            f"""
  <div class="{card_class}" id="{escape(card_anchor_id)}">
    <h2>{escape(item.get('scenario', 'unknown'))}</h2>
    <div><strong>Status:</strong> <span class="status-{escape(item.get('status', 'skipped'))}">{escape(item.get('status', 'skipped'))}</span></div>
    <div><strong>Generated:</strong> {escape(item.get('generated_at', ''))}</div>
    <div><strong>Hostname:</strong> {escape(item.get('hostname', ''))}</div>
    <div><strong>Run Report:</strong> {escape(Path(item.get('report', '')).name)}</div>
    <div><strong>Baseline:</strong> {escape(Path(item.get('baseline_path', '')).name if item.get('baseline_path') else '')}</div>
    <div><strong>History Points:</strong> {item.get('history_count', 0)}</div>
    <div><strong>Trend Metric:</strong> {escape(metric_label)}</div>
    <div><strong>Detail Report:</strong> {'<a href="' + detail_html_href + '">HTML</a>' if detail_html_href else ''} {'<a href="' + detail_json_href + '">JSON</a>' if detail_json_href else ''}</div>
    {sparkline}
    <h3>Metrics</h3>
    <pre>{metrics}</pre>
    <h3>Baseline Metrics</h3>
    <pre>{baseline_metrics}</pre>
    <h3>Delta %</h3>
    <pre>{deltas}</pre>
    <h3>Findings</h3>
    <pre>{findings}</pre>
  </div>
"""
        )
    message_legend_html = ''
    if has_risk_messages:
        message_legend_html = (
            '<div class="message-legend">'
            '<span class="message-legend-label">Message Legend:</span>'
            f'<a class="message-legend-link" href="{first_direction_anchor["Dropped"]}" '
            'title="Jump to the first dropped risk example in Risk Summary">'
            '<span class="message-event message-event-down" title="Dropped: performance regression or throughput decline">'
            '<span class="message-icon message-icon-down" aria-hidden="true">&darr;</span>'
            '<span class="message-chip message-chip-down">Dropped</span>'
            '<span class="message-chip message-chip-value message-chip-value-down">Regression</span>'
            '</span>'
            '</a>'
            f'<a class="message-legend-link" href="{first_direction_anchor["Increased"]}" '
            'title="Jump to the first increased risk example in Risk Summary">'
            '<span class="message-event message-event-up" title="Increased: latency growth or risk increase">'
            '<span class="message-icon message-icon-up" aria-hidden="true">&uarr;</span>'
            '<span class="message-chip message-chip-up">Increased</span>'
            '<span class="message-chip message-chip-value message-chip-value-up">Latency Risk</span>'
            '</span>'
            '</a>'
            '</div>'
        )

    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>NVMe Scenario Dashboard</title>
  <style>
    body {{ font-family: Arial, sans-serif; margin: 24px; color: #1f2937; }}
    h1, h2 {{ margin-bottom: 8px; }}
    .meta {{ margin-bottom: 20px; }}
    .status-pass {{ color: #047857; }}
    .status-warn {{ color: #b45309; }}
    .status-fail {{ color: #b91c1c; }}
    .status-skipped {{ color: #4b5563; }}
    .spotlight-card {{ border: 1px solid #b91c1c; border-radius: 10px; padding: 16px; margin-bottom: 16px; background: #fef2f2; }}
    .spotlight-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }}
    .spotlight-item {{ border: 1px solid #fecaca; border-radius: 8px; padding: 12px; background: #fff7f7; }}
    .spotlight-title {{ font-weight: 700; margin-bottom: 6px; }}
    .scenario-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 16px; }}
    .scenario-card {{ border: 1px solid #d1d5db; border-radius: 8px; padding: 16px; }}
    .scenario-card-fail {{ border-color: #ef4444; background: #fef2f2; }}
    .scenario-card-warn {{ border-color: #f59e0b; background: #fffbeb; }}
    .summary-card {{ border: 1px solid #d1d5db; border-radius: 8px; padding: 16px; margin-bottom: 16px; background: #fcfcfd; }}
    .cluster-card {{ border: 1px solid #d1d5db; border-radius: 8px; padding: 16px; margin-bottom: 16px; background: #fcfcfd; }}
    .top-cause-card {{ border: 1px solid #bfdbfe; border-radius: 10px; padding: 14px 16px; margin: 0 0 16px; background: #eff6ff; }}
    .top-cause-title {{ margin-bottom: 8px; color: #1e3a8a; font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; }}
    .top-cause-main {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 8px; }}
    .top-cause-name {{ font-size: 20px; font-weight: 700; color: #1e40af; }}
    .top-cause-link {{ color: inherit; text-decoration: none; }}
    .top-cause-link:hover {{ text-decoration: underline; }}
    .top-cause-trend {{ display: inline-flex; align-items: center; gap: 4px; padding: 3px 8px; border-radius: 999px; font-size: 12px; font-weight: 700; }}
    .top-cause-trend-new {{ background: #dcfce7; color: #166534; }}
    .top-cause-trend-persistent {{ background: #fef3c7; color: #92400e; }}
    .top-cause-trend-icon {{ font-size: 12px; line-height: 1; }}
    .top-cause-trend-short {{ letter-spacing: 0.02em; }}
    .top-cause-trend-meta {{ display: inline-flex; align-items: center; padding: 3px 8px; border-radius: 999px; background: rgba(255, 255, 255, 0.85); color: #334155; font-size: 12px; font-weight: 600; }}
    .top-cause-trend-legend {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: -2px 0 8px; color: #475569; font-size: 12px; }}
    .top-cause-trend-legend-label {{ font-weight: 700; color: #334155; text-transform: uppercase; letter-spacing: 0.03em; }}
    .top-cause-meta {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; color: #334155; font-size: 13px; }}
    .top-cause-stat {{ display: inline-flex; align-items: center; padding: 3px 8px; border-radius: 999px; background: #dbeafe; color: #1e3a8a; }}
    .top-cause-jump {{ color: #1d4ed8; font-weight: 600; text-decoration: none; }}
    .top-cause-jump:hover {{ text-decoration: underline; }}
    .top-cause-scenarios {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 10px; }}
    .top-cause-scenarios-label {{ color: #334155; font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; }}
    .top-cause-scenario-item {{ display: inline-flex; align-items: center; gap: 6px; }}
    .top-cause-scenario-link {{ display: inline-flex; align-items: center; padding: 4px 10px; border-radius: 999px; background: #ffffff; color: #1d4ed8; text-decoration: none; font-size: 12px; font-weight: 600; border: 1px solid #bfdbfe; }}
    .top-cause-scenario-link:hover {{ text-decoration: underline; background: #dbeafe; }}
    .top-cause-scenario-action {{ display: inline-flex; align-items: center; padding: 3px 8px; border-radius: 999px; background: #dbeafe; color: #1e40af; text-decoration: none; font-size: 11px; font-weight: 700; }}
    .top-cause-scenario-action:hover {{ text-decoration: underline; }}
    .top-cause-scenarios-more-wrap {{ display: inline-flex; flex-direction: column; gap: 8px; }}
    .top-cause-scenarios-more {{ display: inline-flex; align-items: center; padding: 4px 10px; border-radius: 999px; background: #eff6ff; color: #1e40af; text-decoration: none; font-size: 12px; font-weight: 700; border: 1px dashed #93c5fd; cursor: pointer; list-style: none; }}
    .top-cause-scenarios-more::-webkit-details-marker {{ display: none; }}
    .top-cause-scenarios-more:hover {{ text-decoration: underline; background: #dbeafe; }}
    .top-cause-scenarios-more-arrow {{ margin-left: 6px; font-size: 12px; line-height: 1; }}
    .top-cause-scenarios-more-arrow-open {{ display: none; }}
    .top-cause-scenarios-more-state {{ margin-left: 6px; padding: 1px 6px; border-radius: 999px; font-size: 11px; background: rgba(255, 255, 255, 0.8); }}
    .top-cause-scenarios-more-state-open {{ display: none; }}
    .top-cause-scenarios-more-wrap[open] .top-cause-scenarios-more {{ background: #bfdbfe; color: #1e3a8a; border-style: solid; border-color: #60a5fa; box-shadow: 0 0 0 2px rgba(96, 165, 250, 0.18); }}
    .top-cause-scenarios-more-wrap[open] .top-cause-scenarios-more-arrow-collapsed {{ display: none; }}
    .top-cause-scenarios-more-wrap[open] .top-cause-scenarios-more-arrow-open {{ display: inline-flex; }}
    .top-cause-scenarios-more-wrap[open] .top-cause-scenarios-more-state-collapsed {{ display: none; }}
    .top-cause-scenarios-more-wrap[open] .top-cause-scenarios-more-state-open {{ display: inline-flex; color: #1e40af; }}
    .top-cause-scenarios-extra {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }}
    .top-risks-strip {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 10px; }}
    .top-risks-label {{ color: #334155; font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; }}
    .top-risks-hint {{ color: #1e40af; font-size: 12px; font-weight: 600; }}
    .top-risk-link {{ display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px; border-radius: 999px; text-decoration: none; font-size: 12px; font-weight: 600; }}
    .top-risk-link-current {{ box-shadow: inset 0 0 0 1px #2563eb; }}
    .top-risk-link-switchable {{ border: 1px dashed currentColor; opacity: 0.92; }}
    .top-risk-link-switchable:hover {{ opacity: 1; transform: translateY(-1px); }}
    .top-risk-fail {{ background: #fee2e2; color: #b91c1c; }}
    .top-risk-warn {{ background: #fef3c7; color: #b45309; }}
    .top-risk-neutral {{ background: #e5e7eb; color: #374151; }}
    .top-risk-rank {{ font-weight: 700; }}
    .top-risk-name {{ max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .top-risk-count {{ opacity: 0.9; }}
    .top-risk-scenarios {{ padding: 1px 6px; border-radius: 999px; background: rgba(255, 255, 255, 0.7); font-size: 11px; }}
    .top-risk-switch {{ padding: 1px 6px; border-radius: 999px; background: rgba(255, 255, 255, 0.7); font-size: 11px; font-weight: 700; }}
    .top-risk-switch-current {{ background: rgba(219, 234, 254, 0.9); color: #1e40af; }}
    .top-risk-link-switchable .top-risk-switch {{ background: rgba(255, 255, 255, 0.9); color: inherit; border: 1px dashed currentColor; }}
    .top-risk-current {{ padding: 1px 6px; border-radius: 999px; background: rgba(255, 255, 255, 0.7); }}
    .cause-row-active td {{ background: #eff6ff; }}
    .cause-current {{ font-weight: 700; color: #1d4ed8; }}
    .cause-current-badge {{ display: inline-block; margin-left: 6px; padding: 2px 8px; border-radius: 999px; background: #dbeafe; color: #1e40af; font-size: 12px; }}
    .cause-risk-badge {{ display: inline-block; margin-left: 6px; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 700; }}
    .cause-risk-fail {{ background: #fee2e2; color: #b91c1c; }}
    .cause-risk-warn {{ background: #fef3c7; color: #b45309; }}
    .cause-risk-neutral {{ background: #e5e7eb; color: #374151; }}
    .cause-metric {{ display: inline-block; min-width: 28px; text-align: center; padding: 2px 8px; border-radius: 999px; font-weight: 700; }}
    .cause-metric-fail {{ background: #fee2e2; color: #b91c1c; }}
    .cause-metric-warn {{ background: #fef3c7; color: #b45309; }}
    .scenario-scope-badge {{ display: inline-block; margin-right: 6px; padding: 2px 8px; border-radius: 999px; background: #e5e7eb; color: #374151; font-size: 12px; }}
    .nav {{ margin: 0 0 16px; }}
    .nav a {{ margin-right: 12px; }}
    .section-nav {{ margin: 0 0 16px; }}
    .section-nav a {{ margin-right: 12px; }}
    .message-legend {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 0 0 16px; color: #4b5563; font-size: 13px; }}
    .message-legend-label {{ font-weight: 600; color: #374151; }}
    .message-legend-link {{ color: inherit; text-decoration: none; display: inline-flex; }}
    .message-legend-link:hover .message-event {{ outline: 1px solid #93c5fd; }}
    .message-cause-link {{ color: #1d4ed8; text-decoration: none; font-weight: 600; }}
    .message-cause-link:hover {{ text-decoration: underline; }}
    .message-list {{ display: flex; flex-direction: column; align-items: flex-start; gap: 6px; }}
    .message-event {{ display: inline-flex; align-items: center; gap: 6px; padding: 3px; border-radius: 999px; max-width: 100%; }}
    .message-event-down {{ background: #fff1f2; }}
    .message-event-up {{ background: #fffbeb; }}
    .message-icon {{ display: inline-flex; align-items: center; justify-content: center; width: 18px; height: 18px; border-radius: 999px; font-size: 12px; font-weight: 700; }}
    .message-icon-down {{ background: #fecdd3; color: #9f1239; }}
    .message-icon-up {{ background: #fde68a; color: #92400e; }}
    .message-chip {{ display: inline-flex; align-items: center; gap: 4px; padding: 3px 8px; border-radius: 999px; font-size: 12px; }}
    .message-chip-cause {{ background: #dbeafe; color: #1d4ed8; }}
    .message-chip-down {{ background: #fee2e2; color: #b91c1c; }}
    .message-chip-up {{ background: #fef3c7; color: #b45309; }}
    .message-chip-value {{ background: #e5e7eb; color: #374151; }}
    .message-chip-value-down {{ background: #fecdd3; color: #9f1239; }}
    .message-chip-value-up {{ background: #fde68a; color: #92400e; }}
    .filter-bar {{ margin: 0 0 16px; }}
    .filter-pill {{ display: inline-block; margin: 0 8px 8px 0; padding: 6px 10px; border-radius: 999px; background: #eef2ff; color: #3730a3; font-size: 13px; }}
    .filter-pill a {{ color: #1d4ed8; text-decoration: none; margin-left: 6px; }}
    .filter-pill a:hover {{ text-decoration: underline; }}
    .sparkline-wrap {{ margin: 10px 0 14px; border: 1px solid #e5e7eb; border-radius: 6px; padding: 6px; background: #fcfcfd; }}
    .sparkline {{ width: 100%; height: auto; }}
    pre {{ background: #f9fafb; padding: 12px; overflow-x: auto; }}
    .summary-table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    .summary-table th, .summary-table td {{ border: 1px solid #e5e7eb; padding: 8px; text-align: left; vertical-align: top; }}
    .summary-table th {{ background: #f3f4f6; }}
    .table-hint {{ margin: 6px 0 12px; color: #4b5563; font-size: 13px; }}
  </style>
</head>
<body>
  <h1>NVMe Scenario Dashboard</h1>
  <div class="meta">
    <div><strong>Overall Status:</strong> <span class="status-{escape(dashboard.get('overall_status', 'skipped'))}">{escape(dashboard.get('overall_status', 'skipped'))}</span></div>
    <div><strong>Scenario Count:</strong> {dashboard.get('scenario_count', 0)}</div>
    <div><strong>Baseline Dir:</strong> {escape(dashboard.get('baseline_dir', ''))}</div>
    <div><strong>Report Dir:</strong> {escape(dashboard.get('report_dir', ''))}</div>
    <div><strong>Scenario Filter:</strong> {escape(dashboard.get('filters', {}).get('scenario', ''))}</div>
    <div><strong>Status Filter:</strong> {escape(dashboard.get('filters', {}).get('status', ''))}</div>
    <div><strong>Cause Filter:</strong> {escape(dashboard.get('filters', {}).get('cause', ''))}</div>
  </div>
  {'<div class="nav">' + ' | '.join(navigation_links) + '</div>' if navigation_links else ''}
  <div class="section-nav"><strong>Jump To:</strong> <a href="#risk-summary-section">Risk Summary</a> <a href="#risk-causes-section">Risk Causes</a> <a href="#scenario-cards-section">Scenario Cards</a>{' <a href="#fail-spotlight-section">Fail Spotlight</a>' if fail_spotlight_items else ''}</div>
  {message_legend_html}
  {top_cause_html}
  {'<div class="filter-bar"><strong>Active Filters:</strong> ' + ''.join(filter_pills) + '</div>' if filter_pills else ''}
  {'<div class="spotlight-card" id="fail-spotlight-section"><h2>Fail Spotlight</h2><div><strong>Fail Count:</strong> ' + str(risk_summary.get('fail_count', 0)) + '</div><div class="spotlight-grid">' + ''.join(fail_spotlight_items) + '</div></div>' if fail_spotlight_items else ''}
  <div class="summary-card" id="risk-summary-section">
    <h2>Risk Summary</h2>
    <div><strong>Fail Count:</strong> {risk_summary.get('fail_count', 0)}</div>
    <div><strong>Warn Count:</strong> {risk_summary.get('warn_count', 0)}</div>
    <table class="summary-table">
      <thead>
        <tr>
          <th>Scenario</th>
          <th>Status</th>
          <th>Generated</th>
          <th>Messages</th>
        </tr>
      </thead>
      <tbody>
        {''.join(risk_items) if risk_items else '<tr><td colspan="4">No fail/warn scenario</td></tr>'}
      </tbody>
    </table>
  </div>
  <div class="cluster-card" id="risk-causes-section">
    <h2>Risk Causes</h2>
    <div class="table-hint">Sort Priority: Fail &gt; Warn &gt; Count &gt; Cause</div>
    <table class="summary-table">
      <thead>
        <tr>
          <th>Cause</th>
          <th title="Total appearances of this cause across fail/warn scenarios">Count</th>
          <th title="Primary sort key: higher fail count ranks first">Fail</th>
          <th title="Secondary sort key when fail counts tie">Warn</th>
          <th>Scenarios</th>
        </tr>
      </thead>
      <tbody>
        {''.join(cause_cluster_items) if cause_cluster_items else '<tr><td colspan="5">No clustered cause</td></tr>'}
      </tbody>
    </table>
  </div>
  <div class="scenario-grid" id="scenario-cards-section">
    {''.join(cards)}
  </div>
</body>
</html>
"""
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html, encoding='utf-8')
    return output


def _render_trend_chart(history: list[dict[str, Any]], metric_key: str, label: str, color: str) -> str:
    points: list[float] = []
    for item in history:
        value = item.get('metrics', {}).get(metric_key)
        if isinstance(value, (int, float)):
            points.append(float(value))
    if len(points) < 2:
        return ''

    width = 640
    height = 220
    padding = 28
    min_value = min(points)
    max_value = max(points)
    spread = max_value - min_value or 1.0
    step_x = (width - padding * 2) / max(len(points) - 1, 1)

    polyline_points = []
    markers = []
    labels = []
    for index, value in enumerate(points):
        x = padding + index * step_x
        y = height - padding - ((value - min_value) / spread) * (height - padding * 2)
        polyline_points.append(f'{x:.2f},{y:.2f}')
        markers.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3.5" fill="{color}"></circle>')
        labels.append(
            f'<text x="{x:.2f}" y="{height - 8}" text-anchor="middle" font-size="10" fill="#4b5563">{index + 1}</text>'
        )

    return f"""
  <div class="chart-card">
    <div class="chart-title">{escape(label)} ({escape(metric_key)})</div>
    <svg viewBox="0 0 {width} {height}" class="trend-chart" role="img" aria-label="{escape(label)} trend chart">
      <line x1="{padding}" y1="{padding}" x2="{padding}" y2="{height - padding}" stroke="#9ca3af" stroke-width="1"></line>
      <line x1="{padding}" y1="{height - padding}" x2="{width - padding}" y2="{height - padding}" stroke="#9ca3af" stroke-width="1"></line>
      <polyline fill="none" stroke="{color}" stroke-width="2.5" points="{' '.join(polyline_points)}"></polyline>
      {''.join(markers)}
      {''.join(labels)}
      <text x="{padding}" y="16" font-size="11" fill="#4b5563">max: {max_value:.2f}</text>
      <text x="{padding}" y="{height - padding - 6}" font-size="11" fill="#4b5563">min: {min_value:.2f}</text>
    </svg>
  </div>
"""


def _render_trend_section(result: dict[str, Any]) -> str:
    details = result.get('details', {})
    history = details.get('history', [])
    if not history:
        return ''

    charts = [
        _render_trend_chart(history, 'read_iops', 'Read IOPS', '#2563eb'),
        _render_trend_chart(history, 'write_iops', 'Write IOPS', '#059669'),
        _render_trend_chart(history, 'read_bw_bytes', 'Read Bandwidth', '#7c3aed'),
        _render_trend_chart(history, 'write_bw_bytes', 'Write Bandwidth', '#ea580c'),
        _render_trend_chart(history, 'read_lat_ns_mean', 'Read Latency', '#dc2626'),
        _render_trend_chart(history, 'write_lat_ns_mean', 'Write Latency', '#0891b2'),
    ]
    rows = []
    for item in history:
        metrics = item.get('metrics', {})
        baseline_delta = item.get('delta_vs_baseline_pct', {})
        previous_delta = item.get('delta_vs_previous_pct', {})
        rows.append(
            f"""
      <tr>
        <td>{escape(item.get('generated_at', ''))}</td>
        <td>{escape(Path(item.get('report', '')).name)}</td>
        <td>{escape(item.get('hostname', ''))}</td>
        <td>{escape(json.dumps(metrics, ensure_ascii=False))}</td>
        <td>{escape(json.dumps(previous_delta, ensure_ascii=False))}</td>
        <td>{escape(json.dumps(baseline_delta, ensure_ascii=False))}</td>
      </tr>
"""
        )

    return f"""
  <div class="card" id="trend-analysis-charts">
    <h2>{escape(result['name'])} Charts</h2>
    <div class="chart-grid">
      {''.join(chart for chart in charts if chart)}
    </div>
    <h3>Trend History</h3>
    <table class="history-table">
      <thead>
        <tr>
          <th>Generated</th>
          <th>Report</th>
          <th>Hostname</th>
          <th>Metrics</th>
          <th>Delta Vs Previous</th>
          <th>Delta Vs Baseline</th>
        </tr>
      </thead>
      <tbody>
        {''.join(rows)}
      </tbody>
    </table>
  </div>
"""


def write_html_report(summary: RunSummary, template_dir: str | Path, output_path: str | Path) -> Path:
    _ = template_dir
    payload = summary.to_dict()
    result_blocks = []
    trend_sections = []
    navigation_links = []
    for result in payload['results']:
        details = escape(json.dumps(result['details'], indent=2, ensure_ascii=False))
        findings = escape(json.dumps(result['findings'], indent=2, ensure_ascii=False))
        back_link = result.get('details', {}).get('dashboard_back_link', '')
        if back_link:
            navigation_links.append(f'<a href="{escape(str(back_link))}">Back To Dashboard</a>')
        result_blocks.append(
            f"""
  <div class="card">
    <h2>{escape(result['name'])}</h2>
    <div><strong>Kind:</strong> {escape(result['kind'])}</div>
    <div><strong>Status:</strong> <span class="status-{escape(result['status'])}">{escape(result['status'])}</span></div>
    <h3>Details</h3>
    <pre>{details}</pre>
    <h3>Findings</h3>
    <pre>{findings}</pre>
  </div>
"""
        )
        if result.get('name') == 'trend-analysis':
            trend_sections.append(_render_trend_section(result))
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>NVMe Safe Test Report</title>
  <style>
    body {{ font-family: Arial, sans-serif; margin: 24px; color: #1f2937; }}
    h1, h2 {{ margin-bottom: 8px; }}
    .meta {{ margin-bottom: 20px; }}
    .card {{ border: 1px solid #d1d5db; border-radius: 8px; padding: 16px; margin-bottom: 16px; }}
    .status-pass {{ color: #047857; }}
    .status-warn {{ color: #b45309; }}
    .status-fail {{ color: #b91c1c; }}
    .status-skipped {{ color: #4b5563; }}
    pre {{ background: #f9fafb; padding: 12px; overflow-x: auto; }}
    .chart-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 16px; }}
    .chart-card {{ border: 1px solid #e5e7eb; border-radius: 8px; padding: 12px; background: #fcfcfd; }}
    .chart-title {{ font-weight: 600; margin-bottom: 8px; }}
    .trend-chart {{ width: 100%; height: auto; background: #ffffff; }}
    .history-table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    .history-table th, .history-table td {{ border: 1px solid #e5e7eb; padding: 8px; text-align: left; vertical-align: top; }}
    .history-table th {{ background: #f3f4f6; }}
    .nav {{ margin-bottom: 16px; }}
  </style>
</head>
<body>
  <h1>NVMe Safe Test Report</h1>
  <div class="meta">
    <div><strong>Generated:</strong> {escape(payload['generated_at'])}</div>
    <div><strong>Hostname:</strong> {escape(payload['hostname'])}</div>
    <div><strong>Platform:</strong> {escape(payload['platform'])}</div>
    <div><strong>Mode:</strong> {escape(payload['mode'])}</div>
  </div>
  {'<div class="nav">' + ' | '.join(navigation_links) + '</div>' if navigation_links else ''}
  {''.join(trend_sections)}
  {''.join(result_blocks)}
</body>
</html>
"""
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html, encoding='utf-8')
    return output
