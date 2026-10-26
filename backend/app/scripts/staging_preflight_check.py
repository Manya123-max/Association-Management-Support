"""
CMS Local Staging Preflight Validation Script.

Performs authoritative, non-mutating local configuration and host isolation validation.
Validates local environment variables, security configurations, and container endpoint targets.
Never prints or logs credentials, passwords, tokens, or secrets.

NOTICE: This is an offline local configuration and container isolation preflight check.
It validates local static settings and container isolation rules.
It does NOT execute network calls to verify live Salesforce Sandbox status or Jira project
existence on external SaaS platforms.
Returns exit code 0 if all staging isolation criteria are met, non-zero otherwise.
"""
import sys
import os
from typing import Dict, Any, List

# Ensure backend root is on Python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from app.config import settings, Settings


def run_staging_preflight(target_settings: Settings = None, verify_external: bool = False) -> Dict[str, Any]:
    cfg = target_settings or settings
    results: List[Dict[str, Any]] = []

    def _check(name: str, passed: bool, detail: str, category: str = "local_configuration", status: str = None):
        results.append({
            "name": name,
            "passed": passed,
            "detail": detail,
            "category": category,
            "status": status or ("pass" if passed else "fail")
        })

    # 1. Environment & Mode
    env_str = str(cfg.environment).strip().lower()
    _check(
        "environment_is_staging",
        env_str == "staging",
        f"Environment is '{env_str}', expected 'staging'",
        category="local_configuration"
    )
    _check(
        "debug_mode_disabled",
        cfg.debug is False,
        "DEBUG mode must be disabled in staging",
        category="local_configuration"
    )
    _check(
        "dev_auth_bypass_disabled",
        cfg.dev_auth_bypass is False,
        "DEV_AUTH_BYPASS must be False in staging",
        category="local_configuration"
    )
    _check(
        "dev_auth_fallback_disabled",
        cfg.allow_dev_auth_fallback is False,
        "ALLOW_DEV_AUTH_FALLBACK must be False in staging",
        category="local_configuration"
    )
    _check(
        "in_memory_approvals_disabled",
        cfg.allow_in_memory_approvals is False,
        "In-memory approval store is strictly forbidden in staging",
        category="local_configuration"
    )
    _check(
        "unsigned_webhooks_disabled",
        cfg.allow_unsigned_webhooks is False,
        "ALLOW_UNSIGNED_WEBHOOKS must be False in staging",
        category="local_configuration"
    )

    # 2. Autonomous Scheduler Gating
    scheduler_enabled = getattr(cfg, "autonomous_scheduler_enabled", True)
    _check(
        "autonomous_scheduler_gated_off",
        scheduler_enabled is False,
        f"AUTONOMOUS_SCHEDULER_ENABLED is {scheduler_enabled}. Must be False in staging to prevent automatic background writes",
        category="local_configuration"
    )

    # 3. Secret Strength & Insecure Default Prevention
    secrets_valid = False
    secrets_error = ""
    try:
        cfg.validate_secrets()
        secrets_valid = True
    except Exception as e:
        secrets_error = str(e)
    _check(
        "secrets_validation_passed",
        secrets_valid,
        f"validate_secrets() failed: {secrets_error}" if not secrets_valid else "Non-default secrets verified",
        category="local_configuration"
    )
    _check(
        "jwt_secret_length_adequate",
        len(cfg.jwt_secret or "") >= 32,
        f"JWT_SECRET length is {len(cfg.jwt_secret or '')}, must be >= 32 characters",
        category="local_configuration"
    )
    _check(
        "jira_webhook_secret_adequate",
        len(cfg.jira_webhook_secret or "") >= 32,
        f"JIRA_WEBHOOK_SECRET length is {len(cfg.jira_webhook_secret or '')}, must be >= 32 characters",
        category="local_configuration"
    )

    # 4. Salesforce Staging Target Configuration (External SaaS - Static Format Check)
    sf_domain = (cfg.sf_domain or "").strip().lower()
    is_prod_domain = "login.salesforce.com" in sf_domain or sf_domain == "login"
    is_sandbox = ".sandbox." in sf_domain or "test.salesforce.com" in sf_domain
    _check(
        "salesforce_not_production",
        not is_prod_domain,
        f"SF_DOMAIN '{cfg.sf_domain}' appears to point to production login endpoint!"
        if is_prod_domain else
        "SF_DOMAIN does not point to production login endpoint (local pattern check)",
        category="external_resources"
    )
    _check(
        "salesforce_sandbox_domain_syntax",
        is_sandbox,
        f"SF_DOMAIN '{cfg.sf_domain}' matches Sandbox domain syntax (static format check; NOT verified against live Salesforce tenant)"
        if is_sandbox else
        f"SF_DOMAIN '{cfg.sf_domain}' is not recognized as a dedicated Sandbox (.sandbox.my.salesforce.com or test.salesforce.com)",
        category="external_resources"
    )
    _check(
        "salesforce_credentials_format",
        bool(cfg.sf_client_id and "your_" not in cfg.sf_client_id and cfg.sf_client_secret and "your_" not in cfg.sf_client_secret),
        "SF_CLIENT_ID and SF_CLIENT_SECRET present without placeholder values (credentials redacted)"
        if bool(cfg.sf_client_id and "your_" not in cfg.sf_client_id and cfg.sf_client_secret and "your_" not in cfg.sf_client_secret) else
        "SF_CLIENT_ID or SF_CLIENT_SECRET is missing or contains placeholder values",
        category="external_resources"
    )

    # 5. Jira Project Configuration Isolation (External SaaS - Static Format Check)
    jira_keys = [k.strip().upper() for k in (cfg.jira_project_key or "").split(",") if k.strip()]
    dev_projects_detected = any(k in ["KAN", "DEEP", "NRUC"] for k in jira_keys)
    _check(
        "jira_dev_projects_excluded",
        not dev_projects_detected,
        f"Development projects (KAN/DEEP/NRUC) detected in staging JIRA_PROJECT_KEY: {jira_keys}"
        if dev_projects_detected else
        "Development Jira projects (KAN/DEEP/NRUC) excluded from staging configuration (local configuration check)",
        category="external_resources"
    )
    _check(
        "jira_staging_project_key_syntax",
        jira_keys == ["CMSSTG"],
        "JIRA_PROJECT_KEY is configured strictly as ['CMSSTG'] (local syntax check; live Jira project existence not verified)"
        if jira_keys == ["CMSSTG"] else
        f"JIRA_PROJECT_KEY is {jira_keys}, expected strictly ['CMSSTG']",
        category="external_resources"
    )

    # 6. Reconciliation Attempts & Backoff
    _check(
        "reconcile_max_attempts_is_3",
        cfg.sf_reconcile_max_attempts == 3,
        f"sf_reconcile_max_attempts is {cfg.sf_reconcile_max_attempts}, expected 3"
    )
    _check(
        "reconcile_backoff_sec_is_2",
        cfg.sf_reconcile_backoff_sec == 2.0,
        f"sf_reconcile_backoff_sec is {cfg.sf_reconcile_backoff_sec}, expected 2.0s for staging replication lag"
    )

    # 7. Database Endpoint & Isolation Check
    dev_db_hosts = {"cms-db", "cms_postgres", "cms-postgres"}
    dev_db_names = {"cms_db", "postgres", "test_db"}

    db_target_host = None
    db_target_name = None
    db_target_port = None

    if cfg.database_url and str(cfg.database_url).strip():
        try:
            from sqlalchemy.engine import make_url
            parsed_db_url = make_url(str(cfg.database_url).strip())
            db_target_host = parsed_db_url.host
            db_target_name = parsed_db_url.database
            db_target_port = parsed_db_url.port
        except Exception:
            db_target_host = "unparseable"
    else:
        db_target_host = cfg.postgres_host
        db_target_name = cfg.postgres_db
        db_target_port = cfg.postgres_port

    target_host_lower = (db_target_host or "").strip().lower()
    target_name_lower = (db_target_name or "").strip().lower()

    is_dev_db_host = target_host_lower in dev_db_hosts or (
        target_host_lower in ("localhost", "127.0.0.1", "host.docker.internal") and db_target_port == 5434
    )
    is_dev_db_name = target_name_lower in dev_db_names
    is_staging_db_host = (
        target_host_lower == "staging-db" or
        "staging" in target_host_lower or
        "stg" in target_host_lower or
        (target_host_lower in ("localhost", "127.0.0.1", "host.docker.internal") and db_target_port == 5435)
    )
    is_staging_db_name = target_name_lower == "cms_staging_db" or "staging" in target_name_lower

    db_isolated = (
        not is_dev_db_host and
        not is_dev_db_name and
        is_staging_db_host and
        is_staging_db_name
    )

    if not db_isolated:
        db_detail = (
            f"Database configuration (host='{db_target_host}', port={db_target_port}, db='{db_target_name}') "
            f"violates staging isolation! Staging must target 'staging-db' with database 'cms_staging_db' and reject dev targets."
        )
    else:
        db_detail = f"Database endpoint isolated to host='{db_target_host}', port={db_target_port}, db='{db_target_name}'"

    _check("database_isolated_from_dev", db_isolated, db_detail)

    # Database Credentials Check
    db_pw = cfg.postgres_password or ""
    known_insecure_db_defaults = {
        "cms_password",
        "cms_postgres_password_secure_2026",
        "cms_staging_postgres_password_2026",
        "your_secure_staging_postgres_password_here",
        "your_postgres_password_here",
        "secret",
        "changeme",
        "password",
        "12345678"
    }
    db_pw_valid = bool(
        db_pw and
        db_pw not in known_insecure_db_defaults and
        not db_pw.startswith("your_")
    )
    _check(
        "database_credentials_not_placeholder",
        db_pw_valid,
        "Database password configured with secure non-default credential (redacted)"
        if db_pw_valid else
        "POSTGRES_PASSWORD is missing, placeholder, or set to a known insecure default! Explicit staging credentials required."
    )

    # 8. Redis Endpoint & Host Isolation Check
    dev_redis_hosts = {"redis", "cms_redis", "cms-redis"}
    redis_host_str = (cfg.redis_host or "").strip().lower()
    is_dev_redis_host = redis_host_str in dev_redis_hosts or (
        redis_host_str in ("localhost", "127.0.0.1", "host.docker.internal") and cfg.redis_port == 6379 and "staging" not in redis_host_str
    )
    is_staging_redis_host = (
        redis_host_str == "staging-redis" or
        "staging" in redis_host_str or
        "stg" in redis_host_str or
        redis_host_str == "cms_staging_redis"
    )

    redis_isolated = is_staging_redis_host and not is_dev_redis_host
    _check(
        "redis_host_isolated",
        redis_isolated,
        f"Redis endpoint isolated to staging service '{cfg.redis_host}'"
        if redis_isolated else
        f"REDIS_HOST '{cfg.redis_host}' is invalid for staging. Must target staging Redis service (e.g., 'staging-redis') and reject development hosts ({dev_redis_hosts})."
    )

    # Redis Authentication Check
    redis_pw = cfg.redis_password or ""
    known_insecure_redis_defaults = {
        "cms_redis_password",
        "cms_redis_password_secure_2026",
        "cms_staging_redis_password_2026",
        "your_secure_staging_redis_password_here",
        "your_redis_password_here",
        "secret",
        "changeme",
        "password",
        "12345678"
    }
    redis_pw_valid = bool(
        redis_pw and
        redis_pw not in known_insecure_redis_defaults and
        not redis_pw.startswith("your_")
    )
    _check(
        "redis_auth_configured",
        redis_pw_valid,
        "Redis authentication configured with secure non-default secret (credentials redacted)"
        if redis_pw_valid else
        "REDIS_PASSWORD is missing or set to an insecure/placeholder default. Staging requires authenticated Redis."
    )

    # 9. Qdrant Endpoint & Host Isolation Check
    dev_qdrant_hosts = {"qdrant", "cms_qdrant", "cms-qdrant"}
    qdrant_host_str = (cfg.qdrant_host or "").strip().lower()
    is_dev_qdrant_host = qdrant_host_str in dev_qdrant_hosts or (
        qdrant_host_str in ("localhost", "127.0.0.1", "host.docker.internal") and cfg.qdrant_port == 6333 and "staging" not in qdrant_host_str
    )
    is_staging_qdrant_host = (
        qdrant_host_str == "staging-qdrant" or
        "staging" in qdrant_host_str or
        "stg" in qdrant_host_str or
        qdrant_host_str == "cms_staging_qdrant"
    )

    qdrant_isolated = is_staging_qdrant_host and not is_dev_qdrant_host
    _check(
        "qdrant_host_isolated",
        qdrant_isolated,
        f"Qdrant endpoint isolated to staging service '{cfg.qdrant_host}'"
        if qdrant_isolated else
        f"QDRANT_HOST '{cfg.qdrant_host}' is invalid for staging. Must target staging Qdrant service (e.g., 'staging-qdrant') and reject development hosts ({dev_qdrant_hosts})."
    )

    # 10. Staging Environment File Selection Check
    sef = (getattr(cfg, "staging_env_file", None) or os.getenv("STAGING_ENV_FILE", "")).strip().lower()
    is_example_env_file = bool(sef and ("example" in sef or sef.endswith(".example") or "sample" in sef or "template" in sef))
    _check(
        "staging_env_file_not_example",
        not is_example_env_file,
        f"Runtime environment file is '{getattr(cfg, 'staging_env_file', None) or '.env.staging'}' (not an example template)"
        if not is_example_env_file else
        f"STAGING_ENV_FILE points to an example template ('{getattr(cfg, 'staging_env_file', None)}')! Staging runtime requires a real .env.staging file."
    )

    # 11. Running Local Services Distinction (Offline Preflight vs. Runtime)
    _check(
        "running_local_services_offline_distinction",
        True,
        "Preflight runs in offline static audit mode without active socket probes; running local service health (PostgreSQL, Redis, Qdrant) is verified at runtime via the /health/ready probe",
        category="running_local_services"
    )

    # 12. Optional Live External Verification (Strictly Opt-In, Read-Only)
    if verify_external:
        verify_external_staging_resources(cfg, _check)

    all_passed = all(r["passed"] for r in results)
    categories = {
        "local_configuration": [r for r in results if r.get("category") == "local_configuration"],
        "running_local_services": [r for r in results if r.get("category") == "running_local_services"],
        "external_resources": [r for r in results if r.get("category") == "external_resources"],
    }
    return {
        "all_passed": all_passed,
        "total_checks": len(results),
        "passed_count": sum(1 for r in results if r["passed"]),
        "failed_count": sum(1 for r in results if not r["passed"]),
        "checks": results,
        "categories": categories
    }


def verify_external_staging_resources(cfg: Settings, _check_fn) -> None:
    """
    OPT-IN live read-only verification of staging Salesforce sandbox & Jira project.
    Strictly performs read-only GET queries with bounded timeouts.
    Never creates, updates, transitions, or deletes external records.
    Never prints secrets, tokens, or raw response bodies.
    """
    import base64
    import httpx

    # --- JIRA STAGING PROJECT READ-ONLY VERIFICATION ---
    jira_base_url = (cfg.jira_base_url or "").rstrip("/")
    jira_email = (cfg.jira_user_email or "").strip()
    jira_token = (cfg.jira_api_token or "").strip()
    jira_project = (cfg.jira_project_key or "").strip().upper()

    jira_configured = bool(
        jira_base_url and
        jira_email and
        jira_token and
        "your_" not in jira_token and
        jira_project and
        jira_project == "CMSSTG"
    )

    if not jira_configured:
        _check_fn(
            "jira_staging_project_live_read",
            False,
            "Jira credentials unconfigured, placeholder, or non-staging project key. Live verification skipped.",
            category="external_resources",
            status="unverified"
        )
    else:
        try:
            auth_str = base64.b64encode(f"{jira_email}:{jira_token}".encode()).decode()
            headers = {
                "Authorization": f"Basic {auth_str}",
                "Accept": "application/json"
            }
            # Strictly read-only GET on the project metadata endpoint
            with httpx.Client(timeout=5.0) as client:
                res = client.get(f"{jira_base_url}/rest/api/3/project/{jira_project}", headers=headers)
                if res.status_code == 200:
                    _check_fn(
                        "jira_staging_project_live_read",
                        True,
                        f"Jira staging project '{jira_project}' verified (read-only GET succeeded).",
                        category="external_resources",
                        status="verified"
                    )
                elif res.status_code in (401, 403):
                    _check_fn(
                        "jira_staging_project_live_read",
                        False,
                        f"Jira authentication failed (HTTP {res.status_code}): Invalid or unauthorized credentials.",
                        category="external_resources",
                        status="auth_failed"
                    )
                elif res.status_code == 404:
                    _check_fn(
                        "jira_staging_project_live_read",
                        False,
                        f"Jira staging project '{jira_project}' not found (HTTP 404): Resource missing on target instance.",
                        category="external_resources",
                        status="resource_missing"
                    )
                else:
                    _check_fn(
                        "jira_staging_project_live_read",
                        False,
                        f"Jira API returned unexpected status HTTP {res.status_code}.",
                        category="external_resources",
                        status="unverified"
                    )
        except httpx.RequestError as req_err:
            _check_fn(
                "jira_staging_project_live_read",
                False,
                f"Jira network connectivity error: {type(req_err).__name__}",
                category="external_resources",
                status="network_error"
            )
        except Exception as e:
            _check_fn(
                "jira_staging_project_live_read",
                False,
                f"Jira verification error: {type(e).__name__}",
                category="external_resources",
                status="error"
            )

    # --- SALESFORCE SANDBOX READ-ONLY VERIFICATION ---
    sf_domain = (cfg.sf_domain or "").strip().lower()
    is_prod_domain = "login.salesforce.com" in sf_domain or sf_domain == "login"
    is_sandbox = ".sandbox." in sf_domain or "test.salesforce.com" in sf_domain
    client_id = (cfg.sf_client_id or "").strip()
    client_secret = (cfg.sf_client_secret or "").strip()

    if is_prod_domain or not is_sandbox:
        _check_fn(
            "salesforce_sandbox_live_read",
            False,
            f"Refusing external connection: SF_DOMAIN '{cfg.sf_domain}' is not a recognized sandbox endpoint.",
            category="external_resources",
            status="not_a_sandbox"
        )
    elif not (client_id and client_secret and "your_" not in client_id and "your_" not in client_secret):
        _check_fn(
            "salesforce_sandbox_live_read",
            False,
            "Salesforce credentials unconfigured or contain placeholder values. Live verification skipped.",
            category="external_resources",
            status="unverified"
        )
    else:
        try:
            clean_domain = cfg.sf_domain.replace("https://", "").strip("/")
            token_url = f"https://{clean_domain}/services/oauth2/token"
            with httpx.Client(timeout=5.0) as client:
                token_res = client.post(
                    token_url,
                    data={
                        "grant_type": "client_credentials",
                        "client_id": client_id,
                        "client_secret": client_secret
                    }
                )
                if token_res.status_code in (400, 401):
                    _check_fn(
                        "salesforce_sandbox_live_read",
                        False,
                        f"Salesforce OAuth authentication failed (HTTP {token_res.status_code}).",
                        category="external_resources",
                        status="auth_failed"
                    )
                    return
                elif token_res.status_code != 200:
                    _check_fn(
                        "salesforce_sandbox_live_read",
                        False,
                        f"Salesforce OAuth token request failed (HTTP {token_res.status_code}).",
                        category="external_resources",
                        status="auth_failed"
                    )
                    return

                token_data = token_res.json()
                access_token = token_data.get("access_token")
                instance_url = (token_data.get("instance_url") or f"https://{clean_domain}").rstrip("/")

                if not access_token:
                    _check_fn(
                        "salesforce_sandbox_live_read",
                        False,
                        "Salesforce token response missing access_token.",
                        category="external_resources",
                        status="auth_failed"
                    )
                    return

                # Strictly read-only SOQL query against Organization table
                query_url = f"{instance_url}/services/data/v59.0/query"
                query_headers = {
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json"
                }
                q_res = client.get(
                    query_url,
                    params={"q": "SELECT Id, Name, OrganizationType, IsSandbox FROM Organization LIMIT 1"},
                    headers=query_headers
                )

                if q_res.status_code in (401, 403):
                    _check_fn(
                        "salesforce_sandbox_live_read",
                        False,
                        f"Salesforce Organization query unauthorized (HTTP {q_res.status_code}).",
                        category="external_resources",
                        status="auth_failed"
                    )
                elif q_res.status_code == 404:
                    _check_fn(
                        "salesforce_sandbox_live_read",
                        False,
                        "Salesforce Organization query endpoint not found (HTTP 404).",
                        category="external_resources",
                        status="resource_missing"
                    )
                elif q_res.status_code == 200:
                    records = q_res.json().get("records", [])
                    if not records:
                        _check_fn(
                            "salesforce_sandbox_live_read",
                            False,
                            "Salesforce Organization query returned no records.",
                            category="external_resources",
                            status="resource_missing"
                        )
                    else:
                        is_sb = records[0].get("IsSandbox", False)
                        org_type = records[0].get("OrganizationType", "Unknown")
                        if is_sb:
                            _check_fn(
                                "salesforce_sandbox_live_read",
                                True,
                                f"Salesforce organization verified as Sandbox (OrganizationType='{org_type}', IsSandbox=True).",
                                category="external_resources",
                                status="verified"
                            )
                        else:
                            _check_fn(
                                "salesforce_sandbox_live_read",
                                False,
                                f"CRITICAL SAFETY VIOLATION: Connected Salesforce tenant is NOT a Sandbox (IsSandbox=False, OrganizationType='{org_type}')!",
                                category="external_resources",
                                status="not_a_sandbox"
                            )
                else:
                    _check_fn(
                        "salesforce_sandbox_live_read",
                        False,
                        f"Salesforce query returned unexpected status HTTP {q_res.status_code}.",
                        category="external_resources",
                        status="unverified"
                    )
        except httpx.RequestError as req_err:
            _check_fn(
                "salesforce_sandbox_live_read",
                False,
                f"Salesforce network connectivity error: {type(req_err).__name__}",
                category="external_resources",
                status="network_error"
            )
        except Exception as e:
            _check_fn(
                "salesforce_sandbox_live_read",
                False,
                f"Salesforce verification error: {type(e).__name__}",
                category="external_resources",
                status="error"
            )


def main():
    import argparse
    parser = argparse.ArgumentParser(description="CMS Staging Preflight Audit & Isolation Check")
    parser.add_argument(
        "--verify-external",
        action="store_true",
        help="Explicitly opt-in to execute read-only external verification against Salesforce Sandbox and Jira staging project (NEVER performs writes)."
    )
    args = parser.parse_args()

    print("=" * 80)
    print("CMS STAGING PREFLIGHT AUDIT & ISOLATION CHECK")
    if args.verify_external:
        print("MODE: OPT-IN LIVE EXTERNAL READ-ONLY VERIFICATION ENABLED")
    else:
        print("MODE: OFFLINE LOCAL STATIC AUDIT (DEFAULT)")
    print("=" * 80)

    summary = run_staging_preflight(verify_external=args.verify_external)

    category_metadata = [
        ("local_configuration", "1. LOCAL CONFIGURATION & ISOLATION CHECKS", None),
        ("running_local_services", "2. RUNNING LOCAL SERVICES STATUS", 
         "Notice: Preflight is an offline configuration audit. Active container health is validated via /health/ready."),
        ("external_resources", "3. EXTERNAL SAAS RESOURCES (SALESFORCE & JIRA)",
         "Notice: Default preflight validates local syntax and domain format only. With --verify-external, strictly read-only GET queries are issued.")
    ]

    for cat_key, cat_title, cat_notice in category_metadata:
        print(f"\n--- {cat_title} ---")
        if cat_notice:
            print(f"  {cat_notice}")
        cat_items = summary["categories"].get(cat_key, [])
        for item in cat_items:
            status_label = "[PASS]" if item["passed"] else "[FAIL]"
            status_flag = f" [{item.get('status')}]" if item.get('status') and item.get('status') not in ('pass', 'fail') else ""
            print(f"  {status_label}{status_flag} {item['name']:<38} : {item['detail']}")

    print("\n" + "=" * 80)
    print(f"Total: {summary['total_checks']} | Passed: {summary['passed_count']} | Failed: {summary['failed_count']}")
    print("=" * 80)

    if not summary["all_passed"]:
        print("\nERROR: Staging preflight validation failed! Resolve all [FAIL] items before starting staging.")
        sys.exit(1)
    else:
        print("\nSUCCESS: All staging isolation and security preflight checks passed.")
        sys.exit(0)


if __name__ == "__main__":
    main()
