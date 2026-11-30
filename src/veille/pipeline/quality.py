"""Data quality and coverage metrics (spec §8, phase 1 acceptance)."""

from typing import Any

from sqlalchemy import Engine, text

QUERIES: dict[str, str] = {
    "parse_rate": """
        SELECT source, count(*) AS documents,
               count(*) FILTER (WHERE parse_status = 'ok') AS ok,
               count(*) FILTER (WHERE parse_status = 'error') AS errors,
               count(*) FILTER (WHERE parse_status = 'skipped') AS skipped,
               round(100.0 * count(*) FILTER (WHERE parse_status IN ('ok', 'skipped'))
                     / nullif(count(*), 0), 2) AS parse_rate_pct
        FROM raw_documents GROUP BY source ORDER BY source
    """,
    "notices_by_type": """
        SELECT source, notice_type, count(*) AS n,
               count(*) FILTER (WHERE in_scope) AS in_scope
        FROM notices GROUP BY 1, 2 ORDER BY 1, 3 DESC
    """,
    "field_fill_pct": """
        SELECT source, count(*) AS n,
               round(100.0 * count(*) FILTER (WHERE title IS NOT NULL) / count(*), 1) AS title,
               round(100.0 * count(*) FILTER (WHERE description IS NOT NULL) / count(*), 1)
                   AS description,
               round(100.0 * count(*) FILTER (WHERE cpv_main IS NOT NULL) / count(*), 1) AS cpv,
               round(100.0 * count(*) FILTER (WHERE buyer_siret_raw ~ '^[0-9]{14}$')
                     / count(*), 1) AS buyer_siret,
               round(100.0 * count(*) FILTER (WHERE cardinality(departments) > 0) / count(*), 1)
                   AS department,
               round(100.0 * count(*) FILTER (WHERE deadline_at IS NOT NULL
                     AND notice_type = 'contract_notice')
                     / nullif(count(*) FILTER (WHERE notice_type = 'contract_notice'), 0), 1)
                   AS deadline_on_calls,
               round(100.0 * count(*) FILTER (WHERE estimated_value IS NOT NULL) / count(*), 1)
                   AS value
        FROM notices WHERE in_scope GROUP BY source ORDER BY source
    """,
    "scope_audit": """
        SELECT source, coalesce(excluded_reason, '(in scope) ' || (payload_json->>'_scope_rule'))
                   AS reason, count(*) AS n
        FROM notices GROUP BY 1, 2 ORDER BY 1, 3 DESC
    """,
    "procedure_sources": """
        SELECT combo, count(*) AS procedures FROM (
            SELECT procedure_id, string_agg(source, ' + ' ORDER BY source) AS combo
            FROM procedure_sources GROUP BY procedure_id) x
        GROUP BY combo ORDER BY 2 DESC
    """,
    "link_methods": """
        SELECT method, count(*) AS links, round(avg(score)::numeric, 3) AS avg_score
        FROM notice_procedure_links WHERE reverted_at IS NULL GROUP BY 1 ORDER BY 2 DESC
    """,
    "boamp_joue_on_ted": """
        SELECT count(*) AS boamp_joue_notices,
               count(*) FILTER (WHERE EXISTS (
                   SELECT 1 FROM procedure_sources s
                   WHERE s.procedure_id = l.procedure_id AND s.source = 'ted')) AS found_on_ted,
               round(100.0 * count(*) FILTER (WHERE EXISTS (
                   SELECT 1 FROM procedure_sources s
                   WHERE s.procedure_id = l.procedure_id AND s.source = 'ted'))
                   / nullif(count(*), 0), 2) AS pct
        FROM notices n
        JOIN notice_procedure_links l ON l.notice_id = n.id AND l.reverted_at IS NULL
        WHERE n.source = 'boamp' AND n.payload_json->>'famille' = 'JOUE'
          AND n.published_at BETWEEN
              (SELECT min(published_at) FROM notices WHERE source = 'ted')
              AND (SELECT max(published_at) - interval '1 day' FROM notices WHERE source = 'ted')
    """,
    "procedure_relations": """
        SELECT kind, method, count(*) AS n FROM procedure_relations
        WHERE removed_at IS NULL GROUP BY 1, 2 ORDER BY 3 DESC
    """,
    "review_queue": """
        SELECT status, count(*) AS n FROM dedup_candidates GROUP BY 1
    """,
    "decp": """
        SELECT count(*) AS lines, count(matched_procedure_id) AS matched_to_procedure,
               count(*) FILTER (WHERE estimated_end_date BETWEEN current_date + 180
                                AND current_date + 540) AS ending_in_6_18_months
        FROM decp_contracts
    """,
    "organizations": """
        SELECT kind, count(*) AS n, count(siret) AS with_siret,
               count(*) FILTER (WHERE sirene_status = 'ok') AS sirene_ok,
               count(*) FILTER (WHERE sirene_status = 'not_found') AS sirene_not_found
        FROM organizations GROUP BY 1 ORDER BY 1
    """,
    "connector_runs": """
        SELECT DISTINCT ON (connector) connector, mode, status, items_fetched, items_new,
               items_failed, started_at, ended_at
        FROM connector_runs ORDER BY connector, started_at DESC
    """,
}


def quality_report(engine: Engine) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    with engine.connect() as conn:
        for name, sql in QUERIES.items():
            out[name] = [dict(r._mapping) for r in conn.execute(text(sql))]
    return out


def format_markdown(report: dict[str, list[dict[str, Any]]]) -> str:
    lines = []
    for name, rows in report.items():
        lines.append(f"### {name}\n")
        if not rows:
            lines.append("_(empty)_\n")
            continue
        cols = list(rows[0])
        lines.append("| " + " | ".join(cols) + " |")
        lines.append("|" + "---|" * len(cols))
        for r in rows:
            lines.append("| " + " | ".join("" if r[c] is None else str(r[c]) for c in cols) + " |")
        lines.append("")
    return "\n".join(lines)
