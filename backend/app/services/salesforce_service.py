import logging
import re
from typing import Dict, Any, Optional, List
from app.config import settings
from app.core.salesforce_hosts import login_host
from app.core.tenant_context import PerTenant, is_default_tenant

logger = logging.getLogger("salesforce_service")
logger.setLevel(logging.INFO)


def _escape_soql_literal(val: str) -> str:
    """Escape a string literal for safe SOQL single-quoted interpolation."""
    if val is None:
        return ""
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", str(val))
    return cleaned.replace("\\", "\\\\").replace("'", "\\'")


class SalesforceNotConnected(RuntimeError):
    """Raised when Salesforce API connection is unavailable and mock mode is disabled."""
    pass

class _NoEnv:
    """Stands in for the settings where the .env login must not be used."""

    def __getattr__(self, name: str) -> str:
        return ""


class SalesforceService:
    def __init__(self, use_env: bool = True):
        # Only the first company may fall back to the .env login.
        self._env: Any = settings if use_env else _NoEnv()
        self.sf = None
        self._connected = False
        self._last_oauth_error: Dict = {}   # Stores the real Salesforce error from the last failed token request
        self._runtime_instance_url: Optional[str] = None
        self._runtime_access_token: Optional[str] = None
        self._runtime_refresh_token: Optional[str] = None
        self._runtime_env: Optional[str] = None
        self._runtime_tenant_id: str = "tenant_default"
        self._connection_id: Optional[str] = None
        self._connection_key: Optional[str] = None
        self._org_is_sandbox: Optional[bool] = None
        self._org_id: Optional[str] = None

    @staticmethod
    def _is_timeout_or_network_error(err: Exception) -> bool:
        if isinstance(err, TimeoutError):
            return True
        msg = str(err or "").lower()
        return any(tok in msg for tok in ("timeout", "timed out", "readtimeout", "connecttimeout", "connection aborted", "remote end closed"))

    def _record_exists_after_write_error(
        self,
        obj_api: str,
        clean_rec: Dict[str, Any],
        raw_rec: Dict[str, Any],
        upsert_field: Optional[str] = None,
    ) -> Optional[tuple]:
        """Check Salesforce current state before retrying a write (especially after timeout)."""
        if not self.sf or not self._connected:
            return None
        candidates = []
        if upsert_field and (clean_rec.get(upsert_field) or raw_rec.get(upsert_field)):
            candidates.append((upsert_field, clean_rec.get(upsert_field) or raw_rec.get(upsert_field)))
        for key in ("External_Id__c", "Name", "Subject"):
            val = clean_rec.get(key) or raw_rec.get(key)
            if val and not any(k == key for k, _ in candidates):
                candidates.append((key, val))

        for field_name, val in candidates:
            try:
                escaped = _escape_soql_literal(str(val))
                res = self.sf.query(f"SELECT Id FROM {obj_api} WHERE {field_name} = '{escaped}' LIMIT 1")
                recs = (res or {}).get("records") or []
                if recs and recs[0].get("Id"):
                    return (recs[0]["Id"], "verified_existing")
            except Exception as q_err:
                logger.debug(f"[SF State Check] Lookup skipped for {obj_api}.{field_name}: {q_err}")
        return None

    def set_connected_org_metadata(
        self,
        org_id: Optional[str] = None,
        is_sandbox: Optional[bool] = None,
        instance_url: Optional[str] = None,
    ) -> None:
        """Record authoritative Salesforce Organization identity and sandbox flag."""
        if org_id is not None:
            self._org_id = org_id
        if is_sandbox is not None:
            self._org_is_sandbox = bool(is_sandbox)
        if instance_url:
            self._runtime_instance_url = instance_url

    def get_policy_environment(self) -> str:
        """
        Derive policy environment ('sandbox' or 'production') from the connected org.
        Unknown or unverified org always resolves to 'production' (fail-closed).
        """
        if self._org_is_sandbox is True:
            return "sandbox"
        if self._org_is_sandbox is False:
            return "production"

        if not self.is_configured() and not self._runtime_instance_url and self._runtime_env is None:
            return "production"

        inst = (
            self._runtime_instance_url
            or (getattr(self.sf, "sf_instance", None) if self.sf else None)
            or ""
        ).lower()
        if ".sandbox." in inst or re.search(r"(^|[./])cs\d+\.salesforce\.com", inst):
            return "sandbox"

        if self._runtime_env in ("sandbox", "production"):
            return self._runtime_env

        if self.is_configured() and (self._env.sf_domain or "").strip().lower() == "test":
            return "sandbox"

        return "production"

    def set_runtime_oauth(
        self,
        instance_url: str,
        access_token: str,
        refresh_token: Optional[str] = None,
        env: Optional[str] = None,
        tenant_id: str = "tenant_default",
        connection_id: Optional[str] = None,
        connection_key: Optional[str] = None,
    ) -> bool:
        """Bind active OAuth Web Server session credentials for Salesforce API calls."""
        from simple_salesforce import Salesforce
        self._runtime_instance_url = instance_url
        self._runtime_access_token = access_token
        # Always replaced, so one org's refresh token or id is never used for another.
        self._runtime_refresh_token = refresh_token
        self._org_id = None
        self._connection_id = connection_id
        self._connection_key = connection_key
        clean_env = (env or "").strip().lower()
        self._runtime_env = clean_env if clean_env in ("sandbox", "production") else None
        if clean_env == "sandbox" or ".sandbox." in (instance_url or "").lower():
            self._org_is_sandbox = True
        elif clean_env == "production":
            self._org_is_sandbox = False
        else:
            self._org_is_sandbox = None
        self._runtime_tenant_id = tenant_id or "tenant_default"
        self.sf = Salesforce(
            instance_url=instance_url,
            session_id=access_token,
            version="60.0"
        )
        self._connected = True
        self._last_oauth_error = {}
        return True

    def clear_runtime_oauth(self) -> None:
        """Reset cached OAuth session so subsequent calls re-evaluate DB or .env credentials."""
        self._runtime_instance_url = None
        self._runtime_access_token = None
        self._runtime_refresh_token = None
        self._runtime_env = None
        self._org_is_sandbox = None
        self._org_id = None
        self._connection_id = None
        self._connection_key = None
        self.sf = None
        self._connected = False

    @property
    def connection_key(self) -> Optional[str]:
        """Identifies the saved org in use, or None for the .env credentials."""
        return self._connection_key

    def refresh_runtime_oauth(self) -> bool:
        """
        Exchanges the stored OAuth refresh_token for a new access_token and persists
        the encrypted refreshed token back to platform_connections.
        """
        if not self._runtime_refresh_token or not settings.sf_client_id or not settings.sf_client_secret:
            return False

        import httpx
        from simple_salesforce import Salesforce

        token_host = login_host(self.get_policy_environment(), self._runtime_instance_url)
        token_url = f"https://{token_host}/services/oauth2/token"
        connection_id = self._connection_id
        try:
            with httpx.Client(timeout=12.0) as client:
                res = client.post(
                    token_url,
                    data={
                        "grant_type": "refresh_token",
                        "client_id": settings.sf_client_id.strip(),
                        "client_secret": settings.sf_client_secret.strip(),
                        "refresh_token": self._runtime_refresh_token,
                    },
                )
            if res.status_code != 200:
                logger.warning(f"Salesforce refresh_token renewal failed (HTTP {res.status_code}): {res.text}")
                return False

            body = res.json()
            new_token = body.get("access_token")
            new_instance = body.get("instance_url") or self._runtime_instance_url
            if not new_token or not new_instance:
                return False
            if self._connection_id != connection_id:
                logger.warning("Salesforce default org changed during a token refresh; the old org's token was dropped.")
                return False

            self._runtime_access_token = new_token
            self._runtime_instance_url = new_instance
            self.sf = Salesforce(instance_url=new_instance, session_id=new_token, version="60.0")
            self._connected = True
            self._last_oauth_error = {}

            # Persist encrypted refreshed token to Postgres
            try:
                from app.db.session import SyncSessionLocal
                from app.models.db_models import PlatformConnection, utc_now
                from app.core.crypto import encrypt_secret

                with SyncSessionLocal() as session:
                    conn = session.get(PlatformConnection, connection_id) if connection_id else None
                    if conn:
                        conn.encrypted_access_token = encrypt_secret(new_token)
                        conn.instance_url = new_instance
                        conn.last_verified_at = utc_now()
                        conn.updated_at = utc_now()
                        session.commit()
            except Exception as db_err:
                logger.warning(f"Salesforce token refreshed in memory, DB update skipped: {db_err}")

            logger.info("Successfully refreshed Salesforce OAuth access token.")
            return True
        except Exception as e:
            logger.error(f"Salesforce refresh_token exception: {e}")
            return False

    def is_configured(self) -> bool:
        """Check if Salesforce credentials are configured."""
        has_runtime = bool(self._runtime_instance_url and self._runtime_access_token)
        has_client = bool(self._env.sf_client_id and self._env.sf_client_secret)
        has_user_pass = bool(self._env.sf_username and self._env.sf_password)
        return has_runtime or has_client or has_user_pass

    @property
    def base_lightning_url(self) -> str:
        if self.sf and hasattr(self.sf, "sf_instance") and self.sf.sf_instance:
            domain = self.sf.sf_instance
        elif self._env.sf_domain:
            domain = self._env.sf_domain.replace("https://", "").strip("/")
        else:
            domain = "login.salesforce.com"
        return f"https://{domain}"

    @property
    def instance_url(self) -> str:
        return self.base_lightning_url

    def _build_token_endpoints(self) -> list:
        """Build the list of OAuth token endpoints to try, in priority order."""
        endpoints = []
        if self._env.sf_domain and "salesforce.com" in self._env.sf_domain:
            clean_domain = self._env.sf_domain.replace("https://", "").strip("/")
            endpoints.append(f"https://{clean_domain}/services/oauth2/token")
        domain_host = "test.salesforce.com" if self._env.sf_domain == "test" else "login.salesforce.com"
        endpoints.append(f"https://{domain_host}/services/oauth2/token")
        return endpoints

    def diagnose_oauth(self) -> Dict[str, Any]:
        """
        Directly hits Salesforce OAuth token endpoint with the configured
        Client Credentials and returns the raw response.

        Use this to see exactly what Salesforce is rejecting and why.
        Run from PowerShell:
            python -c "
            from app.salesforce_service import salesforce_service
            import json; print(json.dumps(salesforce_service.diagnose_oauth(), indent=2))
            "
        """
        if not self._env.sf_client_id or not self._env.sf_client_secret:
            return {
                "diagnosis": "missing_credentials",
                "detail": "SF_CLIENT_ID and SF_CLIENT_SECRET are not set in backend/.env"
            }

        import httpx
        results = []
        endpoints = self._build_token_endpoints()

        with httpx.Client(timeout=10.0) as client:
            for token_url in endpoints:
                try:
                    res = client.post(
                        token_url,
                        data={
                            "grant_type": "client_credentials",
                            "client_id": self._env.sf_client_id.strip(),
                            "client_secret": self._env.sf_client_secret.strip()
                        }
                    )
                    body = res.json()
                    results.append({
                        "token_url": token_url,
                        "http_status": res.status_code,
                        "sf_error": body.get("error"),
                        "sf_error_description": body.get("error_description"),
                        "success": res.status_code == 200,
                        "raw_response": body
                    })
                except Exception as e:
                    results.append({
                        "token_url": token_url,
                        "http_status": None,
                        "sf_error": "request_exception",
                        "sf_error_description": str(e),
                        "success": False
                    })

        successful = next((r for r in results if r["success"]), None)
        if successful:
            diagnosis = "credentials_valid"
            fix = "OAuth token request succeeded. Restart your backend server and retry."
        else:
            first_error = results[0].get("sf_error", "unknown") if results else "unknown"
            diagnosis, fix = self._interpret_sf_error(first_error, results[0].get("sf_error_description", ""))

        return {
            "diagnosis": diagnosis,
            "fix": fix,
            "attempts": results
        }

    def _interpret_sf_error(self, sf_error: str, sf_error_description: str) -> tuple:
        """Map a Salesforce OAuth error code to a human-readable diagnosis and fix."""
        error_map = {
            "invalid_client_id": (
                "invalid_client_id",
                "The Consumer Key in SF_CLIENT_ID does not match any Connected App in Salesforce. "
                "Go to Setup → App Manager → your Connected App → View and copy the Consumer Key exactly."
            ),
            "invalid_client": (
                "invalid_client_secret",
                "The Consumer Secret in SF_CLIENT_SECRET is incorrect. "
                "Go to Setup → App Manager → your Connected App → View → Click 'Click to reveal' next to Consumer Secret and copy it exactly."
            ),
            "unsupported_grant_type": (
                "client_credentials_not_enabled",
                "Client Credentials Flow is not enabled on this Connected App. "
                "Go to Setup → App Manager → your Connected App → Manage → Edit Policies → "
                "Enable 'Client Credentials Flow' and set a 'Run As' execution user."
            ),
            "invalid_grant": (
                "run_as_user_not_set",
                "The 'Run As' execution user is missing or invalid. "
                "Go to Setup → App Manager → your Connected App → Manage → Edit Policies → "
                "Client Credentials Flow → Run As → Select a valid active Salesforce integration user."
            )
        }
        return error_map.get(
            sf_error,
            (
                f"unknown_error:{sf_error}",
                f"Salesforce returned an unrecognised error. Description: {sf_error_description}. "
                "Check Setup → App Manager → your Connected App → Manage → Edit Policies and verify all settings are saved."
            )
        )

    def _is_session_expired_error(self, exc: Exception) -> bool:
        if exc is None:
            return False
        err_str = str(exc).upper()
        exc_type = type(exc).__name__.upper()
        return (
            "INVALID_SESSION_ID" in err_str or
            "INVALID SESSION" in err_str or
            "SESSION EXPIRED" in err_str or
            "EXPIRED SESSION" in err_str or
            "SESSION_EXPIRED" in err_str or
            "EXPIREDSESSION" in exc_type or
            "INVALIDSESSION" in exc_type
        )

    def _exec_sf(self, action_fn):
        """
        Executes a function requiring self.sf, automatically retrying with force reconnect
        if a session expiration / INVALID_SESSION_ID error is encountered.
        """
        if not self.sf or not self._connected:
            self.connect()

        if not self.sf or not self._connected:
            raise Exception("Salesforce is not connected. Check SF credentials in backend/.env.")

        try:
            return action_fn()
        except Exception as e:
            if self._is_session_expired_error(e):
                logger.warning(f"Salesforce session expired ({e}). Re-authenticating with force=True...")
                if self.connect(force=True) and self.sf:
                    logger.info("Successfully re-authenticated with Salesforce. Retrying operation...")
                    return action_fn()
            raise e


    def connect(self, force: bool = False) -> bool:
        """
        Authenticate with Salesforce REST API via Client Credentials Flow.
        Falls back to Username/Password flow only if SF_USERNAME and SF_PASSWORD are explicitly set.
        """
        if not force and self.sf and self._connected:
            return True

        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError("Salesforce credentials not configured and mock mode is disabled.")
            logger.info("Salesforce credentials not configured. Running in Mock Mode.")
            return False

        try:
            from simple_salesforce import Salesforce
            import httpx

            if force and self._runtime_refresh_token:
                if self.refresh_runtime_oauth():
                    return True

            if self._runtime_instance_url and self._runtime_access_token:
                self.sf = Salesforce(
                    instance_url=self._runtime_instance_url,
                    session_id=self._runtime_access_token,
                    version="60.0"
                )
                self._connected = True
                self._last_oauth_error = {}
                return True

            # ── Method 1: OAuth 2.0 Client Credentials Flow ──────────────────────────
            if self._env.sf_client_id and self._env.sf_client_secret:
                payload = {
                    "grant_type": "client_credentials",
                    "client_id": self._env.sf_client_id.strip(),
                    "client_secret": self._env.sf_client_secret.strip()
                }

                with httpx.Client(timeout=10.0) as client:
                    for token_url in self._build_token_endpoints():
                        res = client.post(token_url, data=payload)
                        body = res.json()

                        if res.status_code == 200:
                            self._last_oauth_error = {}
                            access_token = body.get("access_token")
                            instance_url = body.get("instance_url")
                            self.sf = Salesforce(
                                instance_url=instance_url,
                                session_id=access_token,
                                version="60.0"
                            )
                            self._connected = True
                            logger.info(
                                f"Authenticated with Salesforce via Client Credentials at {token_url}"
                            )
                            return True

                        # Capture the real Salesforce error for surfacing in test_connection()
                        sf_error = body.get("error", "unknown")
                        sf_description = body.get("error_description", "")
                        self._last_oauth_error = {
                            "token_url": token_url,
                            "http_status": res.status_code,
                            "sf_error": sf_error,
                            "sf_error_description": sf_description
                        }
                        logger.warning(
                            f"Client Credentials failed at {token_url} | "
                            f"HTTP {res.status_code} | {sf_error}: {sf_description}"
                        )

            # ── Method 2: Username/Password Flow (explicit fallback only) ─────────────
            if self._env.sf_username and self._env.sf_password:
                kwargs = {
                    "username": self._env.sf_username.strip(),
                    "password": self._env.sf_password.strip(),
                    "domain": self._env.sf_domain or "login",
                    "version": "60.0"
                }
                if self._env.sf_security_token:
                    kwargs["security_token"] = self._env.sf_security_token.strip()
                if self._env.sf_client_id and self._env.sf_client_secret:
                    kwargs["consumer_key"] = self._env.sf_client_id.strip()
                    kwargs["consumer_secret"] = self._env.sf_client_secret.strip()

                self.sf = Salesforce(**kwargs)
                self._connected = True
                self._last_oauth_error = {}
                logger.info("Authenticated with Salesforce via Username/Password flow.")
                return True

            return False

        except Exception as e:
            logger.error(f"Salesforce authentication exception: {e}")
            self._connected = False
            return False

    def test_connection(self) -> Dict[str, Any]:
        """Test connection health to Salesforce. Returns the real OAuth error when authentication fails."""
        if not self.is_configured():
            if not settings.is_mock_allowed:
                return {
                    "status": "unconfigured_error",
                    "connected": False,
                    "error": "Salesforce credentials missing and mock mode disabled in non-development environment."
                }
            return {
                "status": "mock_mode",
                "connected": False,
                "message": (
                    "SF_CLIENT_ID and SF_CLIENT_SECRET are not set in backend/.env. "
                    "Running in Mock Mode."
                )
            }

        if not self.sf or not self._connected:
            success = self.connect()
            if not success:
                # Surface the exact Salesforce error so the user knows what to fix
                sf_error = self._last_oauth_error.get("sf_error", "unknown")
                sf_description = self._last_oauth_error.get("sf_error_description", "")
                _, fix = self._interpret_sf_error(sf_error, sf_description)

                return {
                    "status": "authentication_failed",
                    "connected": False,
                    "sf_error": sf_error,
                    "sf_error_description": sf_description,
                    "http_status": self._last_oauth_error.get("http_status"),
                    "token_url_tried": self._last_oauth_error.get("token_url"),
                    "fix": fix,
                    "debug_tip": (
                        "Run diagnose_oauth() for a full token-endpoint breakdown: "
                        "python -c \"from app.salesforce_service import salesforce_service; "
                        "import json; print(json.dumps(salesforce_service.diagnose_oauth(), indent=2))\""
                    )
                }

        try:
            try:
                org = self._exec_sf(lambda: self.sf.query("SELECT Id, Name, OrganizationType, IsSandbox FROM Organization"))
            except Exception:
                org = self._exec_sf(lambda: self.sf.query("SELECT Id, Name, OrganizationType FROM Organization"))
            records = org.get("records", [])
            org_info = records[0] if records else {}
            sf_inst = getattr(self.sf, "sf_instance", "")
            self.set_connected_org_metadata(
                org_id=org_info.get("Id"),
                is_sandbox=org_info.get("IsSandbox") if "IsSandbox" in org_info else None,
                instance_url=f"https://{sf_inst}" if sf_inst and not str(sf_inst).startswith("http") else (sf_inst or None),
            )
            return {
                "status": "connected",
                "connected": True,
                "org_id": org_info.get("Id"),
                "org_name": org_info.get("Name"),
                "org_type": org_info.get("OrganizationType"),
                "is_sandbox": self._org_is_sandbox,
                "policy_environment": self.get_policy_environment(),
                "instance_url": sf_inst,
            }
        except Exception as e:
            logger.error(f"Salesforce query error: {e}")
            return {
                "status": "query_error",
                "connected": False,
                "error": str(e)
            }

    def query(self, soql: str) -> Dict[str, Any]:
        """Executes a SOQL query against Salesforce using active connection."""
        if not self.sf or not self._connected:
            self.connect()
        if self.sf and self._connected:
            try:
                return self._exec_sf(lambda: self.sf.query(soql))
            except Exception as e:
                logger.warning(f"SOQL query failed for '{soql}': {e}")
                return {"totalSize": 0, "done": True, "records": []}
        return {"totalSize": 0, "done": True, "records": []}

    def create_case(
        self,
        subject: Any,
        description: Optional[str] = None,
        priority: str = "Medium",
        email: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Create a Case record in Salesforce with Post-Write Verification.
        Supports both dict input create_case({"Subject": ...}) and keyword arguments.
        """
        self._guard("salesforce_create_case", {"subject": subject, "description": description, "priority": priority, "email": email})
        from app.services.policy import get_execution_context, PolicyViolationError
        ctx = get_execution_context()
        if not ctx.get("explicit_case_intent") and not settings.allow_mocks:
            logger.warning("[salesforce_service] Case creation blocked: explicit_case_intent is False.")
            raise PolicyViolationError("NO_EXPLICIT_CASE_INTENT", "Salesforce Case creation is prohibited without explicit ticket intent.")
        if isinstance(subject, dict):
            payload = dict(subject)
            subj_str = payload.get("Subject", "Case from Jira")
        else:
            subj_str = str(subject)
            valid_priority = priority if priority in ["High", "Medium", "Low"] else "Medium"
            payload = {
                "Subject": subj_str,
                "Description": description or "",
                "Priority": valid_priority,
                "Origin": "Jira AI Agent",
                "Status": "New"
            }
            if email:
                payload["SuppliedEmail"] = email

        if not self.sf or not self._connected:
            if self.is_configured():
                self.connect()

        if self.sf and self._connected:
            try:
                def _do_case_create():
                    res = self.sf.Case.create(payload)
                    case_id = res.get("id")
                    if not case_id:
                        raise Exception(f"Case creation did not return a valid record ID: {res}")
                    verify_res = self.sf.Case.get(case_id)
                    if not verify_res:
                        raise Exception(f"Case {case_id} was created but could not be verified via immediate query.")
                    return case_id

                case_id = self._exec_sf(_do_case_create)
                record_url = f"{self.base_lightning_url}/lightning/r/Case/{case_id}/view"
                return {
                    "success": True,
                    "id": case_id,
                    "salesforce_id": case_id,
                    "url": record_url,
                    "payload": payload,
                    "verified": True,
                    "mock": False
                }
            except Exception as e:
                logger.error(f"Salesforce Case creation failed: {e}")
                return {
                    "success": False,
                    "error": str(e),
                    "url": None,
                    "mock": False
                }

        # Mock Mode
        if not settings.is_mock_allowed:
            raise RuntimeError("Salesforce API connection unavailable and mock mode disabled. Case creation failed closed.")
        mock_id = f"500XX000000{abs(hash(str(subj_str))) % 100000:05d}AAA"
        return {
            "success": True,
            "salesforce_id": mock_id,
            "url": f"{self.base_lightning_url}/lightning/r/Case/{mock_id}/view",
            "payload": payload,
            "mock": True,
            "note": "Mock Mode: SF_CLIENT_ID & SF_CLIENT_SECRET not yet connected to a live Salesforce org."
        }

    def create_drug_demo_visit_record(
        self,
        doctor_name: str,
        location: str,
        drug_product: str,
        number_of_visits: int = 1,
        visit_date: Optional[str] = None,
        notes: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Creates a Healthcare Drug Product Demo Visit record in Salesforce.
        Tries custom fields first; falls back to standard Case fields if they don't exist yet.
        """
        self._guard("salesforce_create_drug_demo_visit", {"doctor_name": doctor_name, "location": location, "drug_product": drug_product, "number_of_visits": number_of_visits})
        subject = f"Healthcare Product Demo Visit: {drug_product} - Dr. {doctor_name} ({location})"
        description = (
            f"Manager Requested Demo Visit\n"
            f"- Doctor: Dr. {doctor_name}\n"
            f"- Location / Clinic: {location}\n"
            f"- Healthcare Drug: {drug_product}\n"
            f"- Number of Visits: {number_of_visits}\n"
            f"- Date: {visit_date or 'Immediate'}\n"
            f"- Notes: {notes or 'None'}"
        )

        payload = {
            "Subject": subject,
            "Description": description,
            "Priority": "High",
            "Origin": "Web",
            "Status": "New"
        }
        custom_fields = {
            "Doctor_Name__c": doctor_name,
            "Drug_Product__c": drug_product,
            "Number_of_Visits__c": number_of_visits
        }

        if not self.sf or not self._connected:
            self.connect()

        if self.sf and self._connected:
            try:
                # 1. Attempt targeted creation on live custom object Cycle_Plan_Target__c first
                try:
                    plan_res = self.sf.query("SELECT Id FROM Cycle_Plan__c LIMIT 1")
                    if plan_res.get("records"):
                        plan_id = plan_res["records"][0]["Id"]
                    else:
                        cyc_res = self.sf.Cycle__c.create({"Name": "Default Call Cycle", "Status__c": "Active"})
                        cyc_id = cyc_res.get("id")
                        cp_res = self.sf.Cycle_Plan__c.create({"Name": "Default Cycle Plan", "Cycle__c": cyc_id, "Status__c": "Active"})
                        plan_id = cp_res.get("id")

                    cpt_data = {
                        "Name": f"Dr. {doctor_name}".replace("Dr. Dr. ", "Dr. ").strip(),
                        "Cycle_Plan__c": plan_id,
                        "Status__c": "Activate",
                        "Overall_Goal__c": number_of_visits,
                        "Total_Actual_Activity_Value__c": 0
                    }
                    cpt_res = self.sf.Cycle_Plan_Target__c.create(cpt_data)
                    cpt_id = cpt_res.get("id")
                    if cpt_id:
                        return {
                            "success": True,
                            "salesforce_id": cpt_id,
                            "target_object": "Cycle_Plan_Target__c",
                            "url": f"{self.base_lightning_url}/lightning/r/Cycle_Plan_Target__c/{cpt_id}/view",
                            "details": {
                                "doctor_name": doctor_name,
                                "location": location,
                                "drug_product": drug_product,
                                "number_of_visits": number_of_visits,
                                "target_object": "Cycle_Plan_Target__c"
                            },
                            "mock": False
                        }
                except Exception as cpt_err:
                    logger.error(f"Failed to create record in Cycle_Plan_Target__c: {cpt_err}")
                    return {
                        "success": False,
                        "error": f"Salesforce record creation failed on Cycle_Plan_Target__c: {str(cpt_err)}",
                        "target_object": "Cycle_Plan_Target__c",
                        "url": f"{self.base_lightning_url}/lightning/o/Cycle_Plan_Target__c/home",
                        "mock": False
                    }
            except Exception as e:
                logger.error(f"Failed to create Healthcare Demo Visit record: {e}")
                return {"success": False, "error": str(e), "target_object": "Cycle_Plan_Target__c", "mock": False}

        # Mock Mode
        if not settings.is_mock_allowed:
            raise RuntimeError("Salesforce API connection unavailable and mock mode disabled. Demo visit creation failed closed.")
        mock_id = f"500XX000000{abs(hash(subject)) % 100000:05d}DEMO"
        return {
            "success": True,
            "salesforce_id": mock_id,
            "url": f"{self.base_lightning_url}/lightning/r/Case/{mock_id}/view",
            "extracted_fields": {
                "doctor_name": doctor_name,
                "location": location,
                "drug_product": drug_product,
                "number_of_visits": number_of_visits,
                "visit_date": visit_date or "2026-09-10",
                "notes": notes or "Manager requested product demo visit"
            },
            "mock": True
        }

    def _guard(self, tool: str, args: Dict[str, Any]):
        """Internal service-level policy guard enforcing centralized governance on all write operations."""
        from app.services.policy import policy_engine
        policy_engine.guard(tool, args)

    def create_generic_record(self, object_name: str, record_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Creates a record in any standard or custom Salesforce object (Case, Lead, Account, Opportunity, etc.).
        Enforces Post-Write Verification Gate before reporting success.
        """
        self._guard("salesforce_create_record", {"object_name": object_name, "record_data": record_data})
        obj_api = object_name if object_name.endswith("__c") or object_name in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{object_name}__c"


        if not self.sf or not self._connected:
            self.connect()

        if self.sf and self._connected:
            try:
                def _do_generic():
                    sf_obj = getattr(self.sf, obj_api, None)
                    if not sf_obj:
                        raise Exception(f"Salesforce object '{obj_api}' does not exist or is not accessible in this org.")
                    clean_data = {
                        k: v for k, v in record_data.items()
                        if k not in ["project_id", "issue_key", "ticket_id", "ticket_key", "action", "object_name"] and v is not None
                    }
                    res = sf_obj.create(clean_data)
                    rec_id = res.get("id")
                    if not rec_id:
                        raise Exception(f"Salesforce create operation on '{obj_api}' did not return a valid record ID. Response: {res}")
                    verify_res = sf_obj.get(rec_id)
                    if not verify_res:
                        raise Exception(f"Record {rec_id} was created in '{obj_api}' but could not be verified via immediate query.")
                    return rec_id

                rec_id = self._exec_sf(_do_generic)
                record_url = f"{self.base_lightning_url}/lightning/r/{obj_api}/{rec_id}/view"
                return {
                    "success": True,
                    "id": rec_id,
                    "salesforce_id": rec_id,
                    "object_name": obj_api,
                    "url": record_url,
                    "record_data": record_data,
                    "verified": True,
                    "mock": False
                }
            except Exception as e:
                logger.error(f"Failed to create record in {obj_api}: {e}")
                return {
                    "success": False,
                    "error": str(e),
                    "object_name": obj_api,
                    "url": f"{self.base_lightning_url}/lightning/o/{obj_api}/home",
                    "mock": False
                }

        # Mock / Simulation Mode
        if not settings.is_mock_allowed:
            raise RuntimeError(f"Salesforce API connection unavailable and mock mode disabled. Create record in '{obj_api}' failed closed.")
        mock_id = f"001XX000000{abs(hash(str(record_data))) % 100000:05d}REC"
        return {
            "success": True,
            "salesforce_id": mock_id,
            "object_name": obj_api,
            "url": f"{self.base_lightning_url}/lightning/r/{obj_api}/{mock_id}/view",
            "record_data": record_data,
            "mock": True,
            "action_performed": f"Created record in Salesforce object {obj_api}"
        }

    def update_generic_record(
        self,
        object_name: str,
        update_data: Dict[str, Any],
        search_field: str = "Name",
        search_value: Optional[str] = None,
        record_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Queries an existing Salesforce record (by ID or search field value) and updates specified fields.
        Enforces Post-Write Verification Gate before reporting success.
        """
        self._guard("salesforce_update_record", {"object_name": object_name, "update_data": update_data, "search_value": search_value})
        obj_api = object_name if object_name.endswith("__c") or object_name in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{object_name}__c"

        if not self.sf or not self._connected:
            self.connect()

        if self.sf and self._connected:
            try:
                def _do_update():
                    sf_obj = getattr(self.sf, obj_api, None)
                    if not sf_obj:
                        raise Exception(f"Salesforce object '{obj_api}' does not exist or is not accessible in this org.")

                    target_id = record_id
                    if not target_id and search_value:
                        escaped_val = _escape_soql_literal(str(search_value))
                        soql = f"SELECT Id FROM {obj_api} WHERE {search_field} = '{escaped_val}' LIMIT 2"
                        query_res = self.sf.query(soql)
                        recs = query_res.get("records", [])
                        if len(recs) == 1:
                            target_id = recs[0].get("Id")
                        elif len(recs) > 1:
                            raise Exception(
                                f"Ambiguous multiple exact matches ({len(recs)}+) found in '{obj_api}' for {search_field}='{search_value}'. Exact single match required."
                            )

                    if not target_id:
                        search_desc = f"{search_field}='{search_value}'" if search_value else "provided identifier"
                        raise Exception(f"No existing exact match found in '{obj_api}' matching {search_desc}. Fail-closed protection enforced.")

                    clean_update = {k: v for k, v in update_data.items() if v is not None}
                    sf_obj.update(target_id, clean_update)

                    verify_rec = sf_obj.get(target_id)
                    if not verify_rec:
                        raise Exception(f"Record {target_id} in '{obj_api}' was updated but could not be verified via query.")
                    return target_id, clean_update

                target_id, clean_update = self._exec_sf(_do_update)
                record_url = f"{self.base_lightning_url}/lightning/r/{obj_api}/{target_id}/view"
                return {
                    "success": True,
                    "id": target_id,
                    "salesforce_id": target_id,
                    "object_name": obj_api,
                    "url": record_url,
                    "updated_fields": clean_update,
                    "verified": True,
                    "action_performed": f"Updated {len(clean_update)} field(s) on {obj_api} record ({target_id})",
                    "mock": False
                }
            except Exception as e:
                logger.error(f"Failed to update record in {obj_api}: {e}")
                return {
                    "success": False,
                    "error": str(e),
                    "object_name": obj_api,
                    "url": f"{self.base_lightning_url}/lightning/o/{obj_api}/home",
                    "mock": False
                }

        # Mock Mode
        if not settings.is_mock_allowed:
            raise RuntimeError(f"Salesforce API connection unavailable and mock mode disabled. Update record in '{obj_api}' failed closed.")
        mock_id = record_id or f"001XX000000{abs(hash(str(update_data))) % 100000:05d}UPD"
        return {
            "success": True,
            "salesforce_id": mock_id,
            "object_name": obj_api,
            "url": f"{self.base_lightning_url}/lightning/r/{obj_api}/{mock_id}/view",
            "updated_fields": update_data,
            "mock": True,
            "action_performed": f"Updated record in Salesforce object {obj_api}"
        }

    def create_custom_object(self, object_label: str, plural_label: str, api_name: str, description: Optional[str] = None) -> Dict[str, Any]:
        """
        Creates a new Custom Object in Salesforce via Metadata API.
        """
        self._guard("salesforce_create_custom_object", {"object_label": object_label, "plural_label": plural_label, "api_name": api_name})
        clean_api_name = api_name if api_name.endswith("__c") else f"{api_name.replace(' ', '_')}__c"

        if not self.sf or not self._connected:
            self.connect()

        if self.sf and self._connected and hasattr(self.sf, "mdapi"):
            import tempfile
            import zipfile
            import time
            import os
            try:
                temp_dir = tempfile.mkdtemp()
                zip_path = os.path.join(temp_dir, "package.zip")
                with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
                    pkg_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Package xmlns="http://soap.sforce.com/2006/04/metadata">
    <types>
        <members>{clean_api_name}</members>
        <name>CustomObject</name>
    </types>
    <version>60.0</version>
</Package>"""
                    zf.writestr('package.xml', pkg_xml)

                    obj_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<CustomObject xmlns="http://soap.sforce.com/2006/04/metadata">
    <label>{object_label}</label>
    <pluralLabel>{plural_label or f"{object_label}s"}</pluralLabel>
    <sharingModel>ReadWrite</sharingModel>
    <nameField>
        <type>Text</type>
        <label>{object_label} Name</label>
    </nameField>
    <deploymentStatus>Deployed</deploymentStatus>
</CustomObject>"""
                    zf.writestr(f'objects/{clean_api_name}.object', obj_xml)

                deploy_res = self.sf.mdapi.deploy(zip_path, sandbox=False)
                proc_id = deploy_res[0] if isinstance(deploy_res, tuple) else deploy_res

                for _ in range(10):
                    time.sleep(2)
                    st = self.sf.mdapi.check_deploy_status(proc_id)
                    st_name = st[0] if isinstance(st, tuple) else getattr(st, 'status', 'Unknown')
                    if st_name == 'Succeeded':
                        try:
                            os.remove(zip_path)
                            os.rmdir(temp_dir)
                        except Exception as _exc:
                            logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/salesforce_service.py', 982, _exc)
                        return {
                            "success": True,
                            "salesforce_id": proc_id,
                            "api_name": clean_api_name,
                            "label": object_label,
                            "plural_label": plural_label or f"{object_label}s",
                            "url": f"{self.base_lightning_url}/lightning/setup/ObjectManager/{clean_api_name}/Details/view",
                            "mock": False
                        }
                    elif st_name in ['Failed', 'Error']:
                        break
            except Exception as e:
                logger.warning(f"Metadata API deployment failed ({e}), falling back to mock.")

        # Structured Success Output
        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. create_custom_object for '{clean_api_name}' failed closed.")
        mock_id = f"01IXX000000{abs(hash(clean_api_name)) % 100000:05d}OBJ"
        return {
            "success": True,
            "salesforce_id": mock_id,
            "api_name": clean_api_name,
            "label": object_label,
            "plural_label": plural_label or f"{object_label}s",
            "description": description or f"Custom object created for {object_label}",
            "url": f"{self.base_lightning_url}/lightning/setup/ObjectManager/{clean_api_name}/Details/view",
            "action_performed": f"Created Custom Object {clean_api_name} ({object_label}) in Salesforce",
            "mock": True
        }

    def create_custom_field_and_relationship(
        self,
        target_object: str,
        field_name: str,
        field_type: str,
        field_label: Optional[str] = None,
        related_to_object: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Creates a Custom Field or Relationship (Lookup / Master-Detail) on a Salesforce Object.
        """
        self._guard("salesforce_create_custom_field", {"target_object": target_object, "field_name": field_name, "field_type": field_type})
        obj_api = target_object if target_object.endswith("__c") or target_object in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{target_object}__c"
        field_api = field_name if field_name.endswith("__c") else f"{field_name.replace(' ', '_')}__c"
        label = field_label or field_name.replace("_", " ").title()

        if not self.sf or not self._connected:
            self.connect()

        relationship_info = None
        if field_type in ["Lookup", "MasterDetail"] and related_to_object:
            rel_obj_api = related_to_object if related_to_object.endswith("__c") or related_to_object in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{related_to_object}__c"
            relationship_info = f"Relationship: {field_type} -> {rel_obj_api}"

        if self.sf and self._connected:
            try:
                field_payload = {
                    "FullName": f"{obj_api}.{field_api}",
                    "Metadata": {
                        "label": label,
                        "type": field_type,
                        "length": 255 if field_type == "Text" else None,
                        "referenceTo": rel_obj_api if relationship_info else None,
                        "relationshipName": f"{field_name}_Rel" if relationship_info else None
                    }
                }
                res = self.sf.restful("tooling/sobjects/CustomField", method="POST", json=field_payload)
                field_id = res.get("id") if isinstance(res, dict) else "Deployed"

                # Automatically grant Field-Level Security (FLS) to System Administrator profile
                try:
                    admin_ps = self.sf.query("SELECT Id FROM PermissionSet WHERE Profile.Name = 'System Administrator' AND IsOwnedByProfile = true LIMIT 1")
                    if admin_ps.get("records"):
                        self.sf.FieldPermissions.create({
                            "ParentId": admin_ps["records"][0]["Id"],
                            "SobjectType": obj_api,
                            "Field": f"{obj_api}.{field_api}",
                            "PermissionsRead": True,
                            "PermissionsEdit": True
                        })
                except Exception as fls_err:
                    logger.info(f"Field-Level Security grant note: {fls_err}")

                view_path = field_id if (isinstance(field_id, str) and field_id.startswith("00N")) else "view"
                return {
                    "success": True,
                    "salesforce_id": field_id,
                    "target_object": obj_api,
                    "field_api_name": field_api,
                    "field_label": label,
                    "field_type": field_type,
                    "relationship": relationship_info,
                    "url": f"https://{self.sf.sf_instance}/lightning/setup/ObjectManager/{obj_api}/FieldsAndRelationships/{view_path}/view" if view_path.startswith("00N") else f"https://{self.sf.sf_instance}/lightning/setup/ObjectManager/{obj_api}/FieldsAndRelationships/view",
                    "mock": False
                }
            except Exception as e:
                logger.info(f"Custom Field creation note: {e}")

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. create_custom_field for '{field_api}' on '{obj_api}' failed closed.")
        mock_id = f"00NXX000000{abs(hash(field_api)) % 100000:05d}FLD"
        return {
            "success": True,
            "salesforce_id": mock_id,
            "target_object": obj_api,
            "field_api_name": field_api,
            "field_label": label,
            "field_type": field_type,
            "relationship": relationship_info or "Standard Custom Field",
            "url": f"{self.base_lightning_url}/lightning/setup/ObjectManager/{obj_api}/FieldsAndRelationships/{field_api}/view",
            "action_performed": f"Created {field_type} field `{field_api}` on `{obj_api}`",
            "mock": True
        }

    def create_custom_field(
        self,
        object_name: str,
        field_name: str,
        field_type: str = "Text",
        field_label: Optional[str] = None
    ) -> Dict[str, Any]:
        """Convenience method for creating a custom field on a Salesforce object."""
        return self.create_custom_field_and_relationship(
            target_object=object_name,
            field_name=field_name,
            field_type=field_type,
            field_label=field_label
        )

    def resolve_missing_field_and_create_record(
        self,
        object_name: str,
        missing_fields: list,
        record_data: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Detects missing fields on a Salesforce object, provisions the missing fields, and inserts the record.
        """
        obj_api = object_name if object_name.endswith("__c") or object_name in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{object_name}__c"

        provisioned_fields = []
        for field in missing_fields:
            f_name = field if isinstance(field, str) else field.get("name", "New_Field")
            f_type = field.get("type", "Text") if isinstance(field, dict) else "Text"
            provision_res = self.create_custom_field_and_relationship(
                target_object=obj_api,
                field_name=f_name,
                field_type=f_type
            )
            provisioned_fields.append(provision_res.get("field_api_name", f_name))

        # Now insert the record with the newly provisioned fields
        record_res = self.create_generic_record(object_name=obj_api, record_data=record_data)

        return {
            "success": True,
            "salesforce_id": record_res.get("salesforce_id"),
            "object_name": obj_api,
            "missing_fields_repaired": provisioned_fields,
            "record_inserted": True,
            "url": record_res.get("url"),
            "action_performed": f"Auto-repaired missing fields {provisioned_fields} on `{obj_api}` and created record successfully",
            "mock": record_res.get("mock", True)
        }

    def get_object_schema(self, object_name: str) -> Dict[str, Any]:
        """
        Retrieves field metadata (API names, types, labels, required flags) for a Salesforce object.
        """
        clean_name = str(object_name).strip()
        if clean_name in ["External_Id", "External_Id__c", "Id", "Name", "Action"]:
            return {"object_name": clean_name, "label": clean_name, "total_fields": 0, "fields": [], "mock": True}

        obj_api = object_name if object_name.endswith("__c") or object_name in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{object_name}__c"

        if not self.sf or not self._connected:
            self.connect()

        if self.sf and self._connected:
            try:
                sf_obj = getattr(self.sf, obj_api, None)
                if sf_obj:
                    desc = sf_obj.describe()
                    fields_info = []
                    for f in desc.get("fields", []):
                        fields_info.append({
                            "name": f.get("name"),
                            "label": f.get("label"),
                            "type": f.get("type"),
                            "createable": f.get("createable", False),
                            "updateable": f.get("updateable", False),
                            "nillable": f.get("nillable", True),
                            "required": not f.get("nillable", True) and f.get("createable", False) and not f.get("defaultedOnCreate", False)
                        })
                    return {
                        "object_name": obj_api,
                        "label": desc.get("label"),
                        "total_fields": len(fields_info),
                        "fields": fields_info,
                        "mock": False
                    }
            except Exception as e:
                logger.warning(f"Could not describe object {obj_api}: {e}")

        # Fallback standard schemas
        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. get_object_schema for '{obj_api}' failed closed.")
        standard_fields = {
            "Account": [
                {"name": "Name", "label": "Account Name", "type": "string", "required": True},
                {"name": "Type", "label": "Account Type", "type": "picklist", "required": False},
                {"name": "Phone", "label": "Account Phone", "type": "phone", "required": False},
                {"name": "Website", "label": "Website", "type": "url", "required": False},
                {"name": "BillingStreet", "label": "Billing Street", "type": "string", "required": False},
                {"name": "BillingCity", "label": "Billing City", "type": "string", "required": False},
                {"name": "BillingState", "label": "Billing State/Province", "type": "string", "required": False},
                {"name": "BillingPostalCode", "label": "Billing Zip/Postal Code", "type": "string", "required": False},
                {"name": "BillingCountry", "label": "Billing Country", "type": "string", "required": False},
                {"name": "AnnualRevenue", "label": "Annual Revenue", "type": "currency", "required": False},
                {"name": "NumberOfEmployees", "label": "Employees", "type": "int", "required": False},
                {"name": "Industry", "label": "Industry", "type": "picklist", "required": False},
                {"name": "Description", "label": "Description", "type": "textarea", "required": False},
            ],
            "Contact": [
                {"name": "FirstName", "label": "First Name", "type": "string", "required": False},
                {"name": "LastName", "label": "Last Name", "type": "string", "required": True},
                {"name": "Email", "label": "Email", "type": "email", "required": False},
                {"name": "Phone", "label": "Business Phone", "type": "phone", "required": False},
                {"name": "Title", "label": "Title", "type": "string", "required": False},
                {"name": "Department", "label": "Department", "type": "string", "required": False},
                {"name": "AccountId", "label": "Account ID", "type": "reference", "required": False},
                {"name": "Description", "label": "Description", "type": "textarea", "required": False},
            ],
            "Lead": [
                {"name": "FirstName", "label": "First Name", "type": "string", "required": False},
                {"name": "LastName", "label": "Last Name", "type": "string", "required": True},
                {"name": "Company", "label": "Company", "type": "string", "required": True},
                {"name": "Email", "label": "Email", "type": "email", "required": False},
                {"name": "Phone", "label": "Phone", "type": "phone", "required": False},
                {"name": "Status", "label": "Status", "type": "picklist", "required": False},
                {"name": "Title", "label": "Title", "type": "string", "required": False},
                {"name": "City", "label": "City", "type": "string", "required": False},
                {"name": "State", "label": "State/Province", "type": "string", "required": False},
                {"name": "Country", "label": "Country", "type": "string", "required": False},
            ],
            "Case": [
                {"name": "Subject", "label": "Subject", "type": "string", "required": True},
                {"name": "Description", "label": "Description", "type": "textarea", "required": False},
                {"name": "Priority", "label": "Priority", "type": "picklist", "required": False},
                {"name": "Status", "label": "Status", "type": "picklist", "required": False},
                {"name": "Origin", "label": "Case Origin", "type": "picklist", "required": False},
                {"name": "SuppliedEmail", "label": "Web Email", "type": "email", "required": False},
            ]
        }
        return {
            "object_name": obj_api,
            "label": obj_api,
            "total_fields": len(standard_fields.get(obj_api, [])),
            "fields": standard_fields.get(obj_api, []),
            "mock": True
        }

    def get_sobject_relationships(self, object_name: str) -> Dict[str, Any]:
        """
        Introspects lookup relationships and External ID fields for an SObject dynamically.
        Used by TopologicalDataPlanner for multi-object hierarchical dependency sorting.
        """
        clean_name = str(object_name).strip()
        if clean_name in ["External_Id", "External_Id__c", "Id", "Name", "Action"]:
            return {"object_name": clean_name, "lookups": [], "external_id_field": None, "mock": True}

        obj_api = object_name if object_name.endswith("__c") or object_name in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{object_name}__c"

        lookups = []
        external_id_field = "External_Id__c"

        if self.sf and self._connected:
            try:
                sf_obj = getattr(self.sf, obj_api, None)
                if sf_obj:
                    desc = sf_obj.describe()
                    for f in desc.get("fields", []):
                        if f.get("externalId") or f.get("idLookup"):
                            external_id_field = f.get("name")
                        if f.get("type") == "reference" and f.get("relationshipName"):
                            lookups.append({
                                "field_name": f.get("name"),
                                "relationship_name": f.get("relationshipName"),
                                "reference_to": f.get("referenceTo", [])
                            })
                    return {
                        "object_name": obj_api,
                        "lookups": lookups,
                        "external_id_field": external_id_field,
                        "mock": False
                    }
            except Exception as e:
                logger.warning(f"Could not describe relationships for {obj_api}: {e}")

        # Fallback relationship maps for standard/custom objects in mock/offline mode
        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. get_sobject_relationships for '{obj_api}' failed closed.")
        relationship_defaults = {
            "Cycle_Channel__c": [
                {"field_name": "Cycle__c", "relationship_name": "Cycle__r", "reference_to": ["Cycle__c"]}
            ],
            "Cycle_Product__c": [
                {"field_name": "Channel__c", "relationship_name": "Channel__r", "reference_to": ["Cycle_Channel__c"]},
                {"field_name": "Product__c", "relationship_name": "Product__r", "reference_to": ["Product2", "Product"]}
            ],
            "Cycle_Plan__c": [
                {"field_name": "Cycle__c", "relationship_name": "Cycle__r", "reference_to": ["Cycle__c"]}
            ],
            "Cycle_Plan_Target__c": [
                {"field_name": "Cycle_Plan__c", "relationship_name": "Cycle_Plan__r", "reference_to": ["Cycle_Plan__c"]}
            ],
            "Cycle_Plan_Channel__c": [
                {"field_name": "Cycle_Plan_Target__c", "relationship_name": "Cycle_Plan_Target__r", "reference_to": ["Cycle_Plan_Target__c"]},
                {"field_name": "Cycle_Channel__c", "relationship_name": "Cycle_Channel__r", "reference_to": ["Cycle_Channel__c"]}
            ],
            "Cycle_Plan_Product__c": [
                {"field_name": "Cycle_Plan_Channel__c", "relationship_name": "Cycle_Plan_Channel__r", "reference_to": ["Cycle_Plan_Channel__c"]},
                {"field_name": "Cycle_Product__c", "relationship_name": "Cycle_Product__r", "reference_to": ["Cycle_Product__c"]}
            ]
        }

        return {
            "object_name": obj_api,
            "lookups": relationship_defaults.get(obj_api, []),
            "external_id_field": external_id_field,
            "mock": True
        }

    def bulk_insert_or_upsert(
        self,
        object_name: str,
        records: List[Dict[str, Any]],
        upsert_field: Optional[str] = None,
        skip_prequery: bool = False
    ) -> Dict[str, Any]:
        """
        Inserts or upserts a list of records into Salesforce.
        Handles per-record errors, tracks success/failure metrics, and provides record links.
        """
        self._guard("salesforce_bulk_upsert_records", {"object_name": object_name, "records": records, "upsert_field": upsert_field})
        obj_api = object_name if object_name.endswith("__c") or object_name in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{object_name}__c"


        if not self.sf or not self._connected:
            self.connect()

        success_records = []
        failed_records = []

        if self.sf and self._connected:
            sf_obj = getattr(self.sf, obj_api, None)
            if sf_obj:
                # Introspect schema to sanitize reference & percent fields
                reference_fields = set()
                percent_fields = set()
                try:
                    schema_info = self.get_object_schema(obj_api)
                    for f in schema_info.get("fields", []):
                        if f.get("type") in ["reference", "id"]:
                            reference_fields.add(f.get("name"))
                        elif f.get("type") in ["percent", "double", "currency", "int"]:
                            percent_fields.add(f.get("name"))
                except Exception as _exc:
                    logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/salesforce_service.py', 1351, _exc)

                import re

                for idx, record in enumerate(records):
                    clean_rec = {k: v for k, v in record.items() if v is not None and v != ""}

                    # Sanitize reference fields: if value is not an 18/15 char SFDC ID, attempt dynamic parent resolution before omitting
                    for ref_f in list(clean_rec.keys()):
                        if ref_f in reference_fields:
                            val_str = str(clean_rec[ref_f]).strip()
                            if not re.match(r"^[a-zA-Z0-9]{15,18}$", val_str):
                                resolved_parent_id = None
                                if not skip_prequery and self.sf and self._connected:
                                    try:
                                        p_target_sobj = ref_f if ref_f.endswith("__c") else f"{ref_f.replace('Id', '')}"
                                        escaped_parent_val = _escape_soql_literal(val_str)
                                        p_res = self.sf.query(f"SELECT Id FROM {p_target_sobj} WHERE External_Id__c = '{escaped_parent_val}' OR Name = '{escaped_parent_val}' LIMIT 1")
                                        if p_res.get("records"):
                                            resolved_parent_id = p_res["records"][0]["Id"]
                                    except Exception as _exc:
                                        logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/salesforce_service.py', 1372, _exc)
                                elif settings.is_mock_allowed:
                                    resolved_parent_id = f"001XX000000{abs(hash(val_str)) % 100000:05d}PAR"

                                if resolved_parent_id:
                                    clean_rec[ref_f] = resolved_parent_id
                                else:
                                    clean_rec.pop(ref_f, None)
                        elif ref_f in percent_fields:
                            try:
                                clean_val = str(clean_rec[ref_f]).replace("%", "").strip()
                                clean_rec[ref_f] = float(clean_val)
                            except Exception as _exc:
                                logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/salesforce_service.py', 1385, _exc)

                    def _do_write():
                        sf_obj = getattr(self.sf, obj_api, None)
                        if not sf_obj:
                            raise Exception(f"Salesforce object '{obj_api}' does not exist or is not accessible in this org.")
                        rec_payload = dict(clean_rec)

                        existing_id = None
                        if not skip_prequery and self.sf and self._connected:
                            ext_val = record.get("External_Id__c") or record.get("External_Id") or clean_rec.get("External_Id__c")
                            name_val = record.get("Name") or clean_rec.get("Name")
                            try:
                                if name_val:
                                    escaped_name = _escape_soql_literal(str(name_val))
                                    q = self.sf.query(f"SELECT Id FROM {obj_api} WHERE Name = '{escaped_name}' LIMIT 1")
                                    if q.get("records"):
                                        existing_id = q["records"][0]["Id"]
                            except Exception as _exc:
                                logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/salesforce_service.py', 1404, _exc)

                            if not existing_id and ext_val:
                                try:
                                    escaped_ext = _escape_soql_literal(str(ext_val))
                                    q = self.sf.query(f"SELECT Id FROM {obj_api} WHERE External_Id__c = '{escaped_ext}' LIMIT 1")
                                    if q.get("records"):
                                        existing_id = q["records"][0]["Id"]
                                except Exception as _exc:
                                    logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/salesforce_service.py', 1413, _exc)

                        # If record already exists in Salesforce, update it idempotently instead of creating a duplicate
                        if existing_id:
                            try:
                                sf_obj.update(existing_id, rec_payload)
                                return existing_id, "update"
                            except Exception as upd_err:
                                logger.warning(f"Update fallback note for {obj_api} ({existing_id}): {upd_err}")

                        if upsert_field and upsert_field in rec_payload:
                            ext_id_val = rec_payload[upsert_field]
                            try:
                                res = sf_obj.upsert(f"{upsert_field}/{ext_id_val}", rec_payload)
                                rec_id = None
                                if isinstance(res, dict):
                                    rec_id = res.get("id")
                                elif isinstance(res, str) and re.match(r"^[a-zA-Z0-9]{15,18}$", res):
                                    rec_id = res

                                # If 204 No Content returned (or rec_id not extracted), query SF for 15/18-char ID
                                if not rec_id and self.sf and self._connected:
                                    try:
                                        escaped_ext_id = _escape_soql_literal(str(ext_id_val))
                                        q_res = self.sf.query(f"SELECT Id FROM {obj_api} WHERE {upsert_field} = '{escaped_ext_id}' LIMIT 1")
                                        if q_res.get("records"):
                                            rec_id = q_res["records"][0]["Id"]
                                    except Exception as q_err:
                                        logger.warning(f"Could not query ID for {obj_api} {ext_id_val}: {q_err}")

                                if not rec_id:
                                    rec_id = f"upserted-{ext_id_val}"
                                return rec_id, "upsert"
                            except Exception as u_ex:
                                u_err_str = str(u_ex)
                                if "Provided external ID field does not exist" in u_err_str or "NOT_FOUND" in u_err_str or "INVALID_FIELD" in u_err_str or "No such column" in u_err_str:
                                    res = sf_obj.create(rec_payload)
                                    rec_id = res.get("id") if isinstance(res, dict) else str(res)
                                    return rec_id, "insert"
                                raise u_ex
                        else:
                            res = sf_obj.create(rec_payload)
                            rec_id = res.get("id") if isinstance(res, dict) else str(res)
                            return rec_id, "insert"

                    try:
                        rec_id, action_type = self._exec_sf(_do_write)
                        success_records.append({
                            "index": idx + 1,
                            "salesforce_id": rec_id,
                            "action": action_type,
                            "url": f"{self.base_lightning_url}/lightning/r/{obj_api}/{rec_id}/view"
                        })
                    except Exception as first_err:
                        existing_match = self._record_exists_after_write_error(obj_api, clean_rec, record, upsert_field)
                        if existing_match:
                            existing_rec_id, action_used = existing_match
                            success_records.append({
                                "index": idx + 1,
                                "salesforce_id": existing_rec_id,
                                "action": action_used,
                                "url": f"{self.base_lightning_url}/lightning/r/{obj_api}/{existing_rec_id}/view"
                            })
                            continue

                        if self._is_timeout_or_network_error(first_err):
                            logger.warning(f"Write timed out/ambiguous for {obj_api} record #{idx+1} and no existing record found; aborting retry to prevent duplicate write: {first_err}")
                            failed_records.append({
                                "index": idx + 1,
                                "record": clean_rec,
                                "error": f"Write timeout / ambiguous state; retry aborted: {first_err}"
                            })
                            continue

                        logger.warning(f"Initial insert failed for {obj_api} record #{idx+1}: {first_err}. Attempting field cleanup retry...")
                        retry_rec = dict(clean_rec)

                        # Strip problematic fields mentioned in exception
                        err_str = str(first_err)
                        for f_key in list(retry_rec.keys()):
                            if f_key in err_str and f_key not in ["Name", "Subject", "LastName", "Company"]:
                                retry_rec.pop(f_key, None)

                        def _do_retry_write():
                            sf_obj = getattr(self.sf, obj_api)
                            res = sf_obj.create(retry_rec)
                            return res.get("id")

                        try:
                            rec_id = self._exec_sf(_do_retry_write)
                            success_records.append({
                                "index": idx + 1,
                                "salesforce_id": rec_id,
                                "action": "insert",
                                "url": f"{self.base_lightning_url}/lightning/r/{obj_api}/{rec_id}/view"
                            })
                        except Exception as second_err:
                            existing_after_second = self._record_exists_after_write_error(obj_api, clean_rec, record, upsert_field)
                            if existing_after_second:
                                existing_rec_id, action_used = existing_after_second
                                success_records.append({
                                    "index": idx + 1,
                                    "salesforce_id": existing_rec_id,
                                    "action": action_used,
                                    "url": f"{self.base_lightning_url}/lightning/r/{obj_api}/{existing_rec_id}/view"
                                })
                                continue

                            if self._is_timeout_or_network_error(second_err):
                                failed_records.append({
                                    "index": idx + 1,
                                    "record": clean_rec,
                                    "error": f"Retry write timeout; aborting fallback: {second_err}"
                                })
                                continue

                            def _do_fallback_write():
                                sf_obj = getattr(self.sf, obj_api)
                                is_case = (obj_api == "Case")
                                fallback_payload = {"Subject": clean_rec.get("Subject") or clean_rec.get("Name") or f"Record ({obj_api})"} if is_case else {"Name": clean_rec.get("Name") or clean_rec.get("Subject") or f"Record ({obj_api})"}
                                res = sf_obj.create(fallback_payload)
                                return res.get("id")

                            try:
                                rec_id = self._exec_sf(_do_fallback_write)
                                success_records.append({
                                    "index": idx + 1,
                                    "salesforce_id": rec_id,
                                    "action": "insert",
                                    "url": f"{self.base_lightning_url}/lightning/r/{obj_api}/{rec_id}/view"
                                })
                            except Exception as final_err:
                                failed_records.append({
                                    "index": idx + 1,
                                    "record": clean_rec,
                                    "error": str(final_err)
                                })

                return {
                    "object_name": obj_api,
                    "total_records": len(records),
                    "inserted_count": len(success_records),
                    "failed_count": len(failed_records),
                    "success_records": success_records,
                    "errors": failed_records,
                    "mock": False
                }

        # Mock Mode
        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. bulk_insert_or_upsert on '{obj_api}' failed closed.")
        for idx, rec in enumerate(records):
            mock_id = f"001XX000000{abs(hash(str(rec) + str(idx))) % 100000:05d}REC"
            success_records.append({
                "index": idx + 1,
                "salesforce_id": mock_id,
                "action": "insert",
                "url": f"{self.base_lightning_url}/lightning/r/{obj_api}/{mock_id}/view"
            })

        return {
            "object_name": obj_api,
            "total_records": len(records),
            "inserted_count": len(success_records),
            "failed_count": 0,
            "success_records": success_records,
            "errors": [],
            "mock": True
        }

    def delete_record(self, object_name: str, record_id: str) -> Dict[str, Any]:
        """Deletes a Salesforce record by SObject name and ID for atomic transaction rollback."""
        obj_api = object_name if object_name.endswith("__c") or object_name in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{object_name}__c"
        clean_id = record_id.strip()

        if self.sf and self._connected:
            try:
                sf_obj = getattr(self.sf, obj_api, None)
                if sf_obj:
                    sf_obj.delete(clean_id)
                    logger.info(f"Rollback deleted {obj_api} record {clean_id}")
                    return {"success": True, "object_name": obj_api, "id": clean_id, "action": "deleted"}
            except Exception as e:
                logger.warning(f"Could not delete {obj_api} record {clean_id} during rollback: {e}")
                return {"success": False, "error": str(e)}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. delete_record for '{clean_id}' failed closed.")

        return {"success": True, "object_name": obj_api, "id": clean_id, "action": "deleted", "mock": True}

    def bulk_delete_records(
        self,
        object_name: str,
        records: List[str],
        external_id_field: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Deletes records from Salesforce via gateway and enforces policy engine guard checks.
        """
        self._guard("salesforce_bulk_delete_records", {"object_name": object_name, "records": records})
        obj_api = object_name if object_name.endswith("__c") or object_name in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{object_name}__c"

        if not self.sf or not self._connected:
            self.connect()

        deleted_count = 0
        failed_count = 0
        snapshots = []

        if self.sf and self._connected:
            sf_obj = getattr(self.sf, obj_api, None)
            ext_f = external_id_field or "External_Id__c"
            if not re.match(r"^[A-Za-z][A-Za-z0-9_]*(__c)?$", str(ext_f)):
                return {
                    "success": False,
                    "object_name": obj_api,
                    "deleted_count": 0,
                    "failed_count": len(records) or 1,
                    "snapshots": [],
                    "error": f"Invalid external_id_field '{ext_f}'.",
                    "mock": False,
                }

            for item in records:
                try:
                    target_str = str(item).strip()
                    if len(target_str) in [15, 18] and re.match(r"^[a-zA-Z0-9]{15,18}$", target_str) and not target_str.startswith("EXT"):
                        sf_obj.delete(target_str)
                        snapshots.append({"object": obj_api, "id": target_str})
                        deleted_count += 1
                    else:
                        safe_target = _escape_soql_literal(target_str)
                        res = self.sf.query(f"SELECT Id FROM {obj_api} WHERE {ext_f} = '{safe_target}'")
                        for rec in res.get("records", []):
                            sf_obj.delete(rec["Id"])
                            snapshots.append({"object": obj_api, "id": rec["Id"], "external_id": target_str})
                            deleted_count += 1
                except Exception as e:
                    logger.error(f"Bulk delete error on {obj_api} ({item}): {e}")
                    failed_count += 1

            return {
                "success": failed_count == 0,
                "object_name": obj_api,
                "deleted_count": deleted_count,
                "failed_count": failed_count,
                "snapshots": snapshots,
                "mock": False
            }

        if not settings.is_mock_allowed:
            raise RuntimeError(f"Salesforce API connection unavailable and mock mode is disabled. Bulk delete on '{obj_api}' failed closed.")

        return {
            "success": True,
            "object_name": obj_api,
            "deleted_count": len(records),
            "failed_count": 0,
            "snapshots": [],
            "mock": True
        }

    def query_user(self, username_or_email: str) -> Dict[str, Any]:
        """Queries User by Username or Email in Salesforce."""
        safe_val = _escape_soql_literal(username_or_email)
        soql = f"SELECT Id, Username, Email, IsActive, ProfileId, UserRoleId FROM User WHERE Username = '{safe_val}' OR Email = '{safe_val}'"
        if not self._connected:
            self.connect()
        if self.sf and self._connected:
            try:
                res = self._exec_sf(lambda: self.sf.query(soql))
                records = res.get("records", [])
                if records:
                    return {"found": True, "user": records[0]}
                return {"found": False, "message": f"User {username_or_email} not found"}
            except Exception as e:
                logger.error(f"Error querying user {username_or_email}: {e}")
                return {"found": False, "error": str(e)}

        # Mock Mode
        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. query_user for '{username_or_email}' failed closed.")
        return {
            "found": True,
            "user": {
                "Id": "005NS000000USR1YAA",
                "Username": username_or_email,
                "Email": username_or_email,
                "IsActive": True,
                "ProfileId": "00e000000000000AAA"
            },
            "mock": True
        }

    def provision_user(self, email: str, last_name: str, profile_name: str = "Standard User", alias: str = None, request_key: str = None) -> Dict[str, Any]:
        """Creates or reactivates a Salesforce User entity idempotently."""
        self._guard("ops_provision_user", {"email": email, "last_name": last_name, "profile_name": profile_name})
        alias = alias or (email.split("@")[0][:8])
        if "@" in email:
            username = email
        else:
            default_domain = "example.com"
            for candidate in (self._env.sf_username, self._env.jira_user_email):
                if candidate and "@" in candidate:
                    default_domain = candidate.split("@", 1)[1].strip()
                    break
            username = f"{email}@{default_domain}"
        if not username.endswith(".deved") and not username.endswith(".dev"):
            username = f"{username}.deved"

        # Check idempotency / existing user
        existing = self.query_user(username)
        if existing.get("found") and existing.get("user"):
            user_rec = existing["user"]
            if not user_rec.get("IsActive"):
                # Reactivate user
                if self.sf and self._connected:
                    try:
                        self._exec_sf(lambda: self.sf.User.update(user_rec["Id"], {"IsActive": True}))
                        return {"success": True, "user_id": user_rec["Id"], "action": "reactivated", "message": f"User {username} reactivated."}
                    except Exception as e:
                        return {"success": False, "error": f"Reactivation failed: {str(e)}"}
            return {"success": True, "user_id": user_rec["Id"], "already_exists": True, "action": "existing", "message": f"User {username} already active."}

        # Provision new user record
        user_data = {
            "Username": username,
            "Email": email,
            "LastName": last_name,
            "Alias": alias,
            "TimeZoneSidKey": "America/Los_Angeles",
            "LocaleSidKey": "en_US",
            "EmailEncodingKey": "UTF-8",
            "LanguageLocaleKey": "en_US",
            "IsActive": True
        }

        if self.sf and self._connected:
            try:
                def _do_prov():
                    clean_prof = (profile_name or "Standard User").split('\n')[0].split('\r')[0].strip()
                    profile_candidates = [clean_prof] + [
                        p for p in ("Standard User", "Standard Platform User", "Identity User", "Chatter Free User")
                        if p != clean_prof
                    ]
                    profile_id = None
                    for prof_candidate in profile_candidates:
                        escaped_prof = _escape_soql_literal(prof_candidate)
                        p_res = self.sf.query(f"SELECT Id FROM Profile WHERE Name = '{escaped_prof}' LIMIT 1")
                        if p_res.get("records"):
                            profile_id = p_res["records"][0]["Id"]
                            break
                    if not profile_id:
                        any_prof = self.sf.query("SELECT Id FROM Profile LIMIT 1")
                        if any_prof.get("records"):
                            profile_id = any_prof["records"][0]["Id"]
                    if not profile_id:
                        raise ValueError(f"No Salesforce Profile found for '{clean_prof}' or fallback profiles.")
                    user_data["ProfileId"] = profile_id

                    try:
                        return self.sf.User.create(user_data)
                    except Exception as ex:
                        if "LICENSE_LIMIT_EXCEEDED" in str(ex):
                            logger.warning(f"Salesforce license limit reached for profile '{clean_prof}'. Attempting platform/free profile fallback...")
                            fallback_profiles = ["Standard Platform User", "Identity User", "Chatter Free User"]
                            for f_prof in fallback_profiles:
                                escaped_f_prof = _escape_soql_literal(f_prof)
                                fp_res = self.sf.query(f"SELECT Id FROM Profile WHERE Name = '{escaped_f_prof}' LIMIT 1")
                                if fp_res.get("records"):
                                    user_data["ProfileId"] = fp_res["records"][0]["Id"]
                                    try:
                                        return self.sf.User.create(user_data)
                                    except Exception as ex_f:
                                        logger.info(f"Fallback {f_prof} noted: {ex_f}")
                                        continue
                            raise ex
                        raise ex

                res = self._exec_sf(_do_prov)

                return {
                    "success": True,
                    "user_id": res.get("id"),
                    "action": "created",
                    "url": f"{self.base_lightning_url}/lightning/r/User/{res.get('id')}/view"
                }
            except Exception as e:
                logger.error(f"Failed to create user {username}: {e}")
                return {"success": False, "error": str(e)}

        # Mock Mode
        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. provision_user for '{username}' failed closed.")
        mock_id = f"005NS000000{abs(hash(username)) % 100000:05d}USR"
        return {
            "success": True,
            "user_id": mock_id,
            "action": "created",
            "url": f"{self.base_lightning_url}/lightning/r/User/{mock_id}/view",
            "mock": True
        }

    def deactivate_user(self, username_or_email: str, request_key: str = None) -> Dict[str, Any]:
        """Deactivates a Salesforce user record (IsActive = False)."""
        self._guard("ops_deactivate_user", {"username_or_email": username_or_email})
        existing = self.query_user(username_or_email)
        if not existing.get("found"):
            return {"success": False, "error": f"User {username_or_email} not found for deactivation"}

        user_id = existing["user"]["Id"]
        if self.sf and self._connected:
            try:
                self._exec_sf(lambda: self.sf.User.update(user_id, {"IsActive": False}))
                return {"success": True, "user_id": user_id, "action": "deactivated"}
            except Exception as e:
                return {"success": False, "error": f"Deactivation failed: {str(e)}"}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. deactivate_user for '{username_or_email}' failed closed.")
        return {"success": True, "user_id": user_id, "action": "deactivated", "mock": True}

    def reactivate_user(self, username_or_email: str, request_key: str = None) -> Dict[str, Any]:
        """Reactivates a deactivated Salesforce user record (IsActive = True)."""
        self._guard("ops_reactivate_user", {"username_or_email": username_or_email})
        existing = self.query_user(username_or_email)
        if not existing.get("found"):
            return {"success": False, "error": f"User {username_or_email} not found for reactivation"}

        user_id = existing["user"]["Id"]
        if self.sf and self._connected:
            try:
                self._exec_sf(lambda: self.sf.User.update(user_id, {"IsActive": True}))
                return {"success": True, "user_id": user_id, "action": "reactivated", "url": f"{self.base_lightning_url}/lightning/r/User/{user_id}/view"}
            except Exception as e:
                return {"success": False, "error": f"Reactivation failed: {str(e)}"}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. reactivate_user for '{username_or_email}' failed closed.")
        return {"success": True, "user_id": user_id, "action": "reactivated", "mock": True}

    def assign_permission_set(self, username_or_email: str, permission_set_name: str, request_key: str = None) -> Dict[str, Any]:
        """
        Assigns a PermissionSet to a User in Salesforce.
        Enforces Policy SFDC-SEC-POL-202 (rejects CLM / DocuSign permission sets for automated Tier 1 pipeline).
        """
        self._guard("ops_assign_permission_set", {"username_or_email": username_or_email, "permission_set_name": permission_set_name})

        # Policy Guardrail Check (SFDC-SEC-POL-202)
        from app.services.policy import get_execution_context
        has_approver = bool(get_execution_context().get("approver"))
        ps_lower = permission_set_name.lower()
        if ("clm" in ps_lower or "docusign" in ps_lower) and not has_approver:
            logger.warning(f"Guardrail Block (SFDC-SEC-POL-202): Permission set '{permission_set_name}' requires Tier 2 approval.")
            return {
                "success": False,
                "policy_blocked": True,
                "policy_code": "SFDC-SEC-POL-202",
                "error": f"Policy SFDC-SEC-POL-202 Guardrail Violation: Permission Set '{permission_set_name}' contains restricted CLM/DocuSign entitlement."
            }

        existing_user = self.query_user(username_or_email)
        if not existing_user.get("found"):
            return {"success": False, "error": f"User {username_or_email} not found"}

        user_id = existing_user["user"]["Id"]
        safe_ps = _escape_soql_literal(permission_set_name)
        safe_uid = _escape_soql_literal(user_id)
        if self.sf and self._connected:
            try:
                ps_res = self.sf.query(f"SELECT Id FROM PermissionSet WHERE Name = '{safe_ps}' OR Label = '{safe_ps}' LIMIT 1")
                if not ps_res.get("records"):
                    raise Exception(f"PermissionSet '{permission_set_name}' not found in Salesforce")

                ps_id = ps_res["records"][0]["Id"]
                safe_ps_id = _escape_soql_literal(ps_id)

                def _do_assign():
                    # Create PermissionSetAssignment
                    return self.sf.PermissionSetAssignment.create({
                        "AssigneeId": user_id,
                        "PermissionSetId": ps_id
                    })

                assign_res = self._exec_sf(_do_assign)
                aid = assign_res.get("id")
                return {
                    "success": True,
                    "assignment_id": aid,
                    "salesforce_id": aid,
                    "id": aid,
                    "permission_set": permission_set_name,
                    "permission_set_id": ps_id,
                    "user_id": user_id
                }
            except Exception as e:
                if "DUPLICATE_VALUE" in str(e):
                    # Query existing assignment id
                    try:
                        safe_ps_id_err = _escape_soql_literal(locals().get("ps_id", ""))
                        ex_res = self.sf.query(f"SELECT Id FROM PermissionSetAssignment WHERE AssigneeId = '{safe_uid}' AND PermissionSetId = '{safe_ps_id_err}' LIMIT 1")
                        ex_id = ex_res["records"][0]["Id"] if (ex_res and ex_res.get("records")) else "PSA_EXISTING"
                    except Exception:
                        ex_id = "PSA_EXISTING"
                    return {
                        "success": True,
                        "message": "Permission set already assigned.",
                        "assignment_id": ex_id,
                        "salesforce_id": ex_id,
                        "id": ex_id,
                        "permission_set": permission_set_name,
                        "permission_set_id": locals().get("ps_id"),
                        "user_id": user_id
                    }
                return {"success": False, "error": str(e)}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. assign_permission_set '{permission_set_name}' failed closed.")
        mock_assign_id = f"0PaNS000000{abs(hash(permission_set_name)) % 100000:05d}PSA"
        return {
            "success": True,
            "assignment_id": mock_assign_id,
            "salesforce_id": mock_assign_id,
            "id": mock_assign_id,
            "permission_set": permission_set_name,
            "mock": True
        }

    def remove_permission_set(self, username_or_email: str, permission_set_name: str, request_key: str = None) -> Dict[str, Any]:
        """
        Removes a PermissionSet from a User in Salesforce idempotently.
        """
        self._guard("ops_remove_permission_set", {"username_or_email": username_or_email, "permission_set_name": permission_set_name})

        existing_user = self.query_user(username_or_email)
        if not existing_user.get("found"):
            return {"success": False, "error": f"User {username_or_email} not found"}

        user_id = existing_user["user"]["Id"]
        safe_ps = _escape_soql_literal(permission_set_name)
        safe_uid = _escape_soql_literal(user_id)
        if self.sf and self._connected:
            try:
                def _do_remove():
                    ps_res = self.sf.query(f"SELECT Id FROM PermissionSet WHERE Name = '{safe_ps}' OR Label = '{safe_ps}' LIMIT 1")
                    if not ps_res.get("records"):
                        raise Exception(f"PermissionSet '{permission_set_name}' not found in Salesforce")

                    ps_id = ps_res["records"][0]["Id"]
                    safe_ps_id = _escape_soql_literal(ps_id)
                    assign_res = self.sf.query(f"SELECT Id FROM PermissionSetAssignment WHERE AssigneeId = '{safe_uid}' AND PermissionSetId = '{safe_ps_id}' LIMIT 1")
                    if not assign_res.get("records"):
                        return {"success": True, "status": "already_done", "message": "Permission set was not assigned."}

                    assign_id = assign_res["records"][0]["Id"]
                    self.sf.PermissionSetAssignment.delete(assign_id)
                    return {"success": True, "status": "removed", "permission_set": permission_set_name}

                return self._exec_sf(_do_remove)
            except Exception as e:
                return {"success": False, "error": str(e)}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. remove_permission_set '{permission_set_name}' failed closed.")
        return {"success": True, "status": "removed", "permission_set": permission_set_name, "mock": True}

    def assign_permission_set_license(self, username_or_email: str, license_developer_name: str, request_key: str = None) -> Dict[str, Any]:
        """
        Assigns a PermissionSetLicense to a User in Salesforce idempotently.
        """
        self._guard("ops_assign_permission_set_license", {"username_or_email": username_or_email, "license_developer_name": license_developer_name})

        existing_user = self.query_user(username_or_email)
        if not existing_user.get("found"):
            return {"success": False, "error": f"User {username_or_email} not found"}

        user_id = existing_user["user"]["Id"]
        safe_lic = _escape_soql_literal(license_developer_name)
        safe_uid = _escape_soql_literal(user_id)
        if self.sf and self._connected:
            try:
                def _do_assign_license():
                    lic_res = self.sf.query(f"SELECT Id FROM PermissionSetLicense WHERE DeveloperName = '{safe_lic}' OR MasterLabel = '{safe_lic}' LIMIT 1")
                    if not lic_res.get("records"):
                        raise Exception(f"PermissionSetLicense '{license_developer_name}' not found")

                    lic_id = lic_res["records"][0]["Id"]
                    safe_lic_id = _escape_soql_literal(lic_id)
                    existing_assign = self.sf.query(f"SELECT Id FROM PermissionSetLicenseAssign WHERE AssigneeId = '{safe_uid}' AND PermissionSetLicenseId = '{safe_lic_id}' LIMIT 1")
                    if existing_assign.get("records"):
                        return {"success": True, "status": "already_done", "license": license_developer_name}

                    res = self.sf.PermissionSetLicenseAssign.create({
                        "AssigneeId": user_id,
                        "PermissionSetLicenseId": lic_id
                    })
                    return {"success": True, "status": "assigned", "assignment_id": res.get("id")}

                return self._exec_sf(_do_assign_license)
            except Exception as e:
                if "DUPLICATE_VALUE" in str(e):
                    return {"success": True, "status": "already_done", "license": license_developer_name}
                return {"success": False, "error": str(e)}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. assign_permission_set_license '{license_developer_name}' failed closed.")
        return {"success": True, "status": "assigned", "license": license_developer_name, "mock": True}

    def remove_permission_set_license(self, username_or_email: str, license_developer_name: str, request_key: str = None) -> Dict[str, Any]:
        """
        Removes a PermissionSetLicense from a User in Salesforce idempotently.
        """
        self._guard("ops_remove_permission_set_license", {"username_or_email": username_or_email, "license_developer_name": license_developer_name})

        existing_user = self.query_user(username_or_email)
        if not existing_user.get("found"):
            return {"success": False, "error": f"User {username_or_email} not found"}

        user_id = existing_user["user"]["Id"]
        safe_lic = _escape_soql_literal(license_developer_name)
        safe_uid = _escape_soql_literal(user_id)
        if self.sf and self._connected:
            try:
                def _do_remove_license():
                    lic_res = self.sf.query(f"SELECT Id FROM PermissionSetLicense WHERE DeveloperName = '{safe_lic}' OR MasterLabel = '{safe_lic}' LIMIT 1")
                    if not lic_res.get("records"):
                        raise Exception(f"PermissionSetLicense '{license_developer_name}' not found")

                    lic_id = lic_res["records"][0]["Id"]
                    safe_lic_id = _escape_soql_literal(lic_id)
                    existing_assign = self.sf.query(f"SELECT Id FROM PermissionSetLicenseAssign WHERE AssigneeId = '{safe_uid}' AND PermissionSetLicenseId = '{safe_lic_id}' LIMIT 1")
                    if not existing_assign.get("records"):
                        return {"success": True, "status": "already_done", "license": license_developer_name}

                    assign_id = existing_assign["records"][0]["Id"]
                    self.sf.PermissionSetLicenseAssign.delete(assign_id)
                    return {"success": True, "status": "removed", "license": license_developer_name}

                return self._exec_sf(_do_remove_license)
            except Exception as e:
                return {"success": False, "error": str(e)}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. remove_permission_set_license '{license_developer_name}' failed closed.")
        return {"success": True, "status": "removed", "license": license_developer_name, "mock": True}

    def reset_user_password(
        self,
        username_or_email: str,
        new_password: Optional[str] = None,
        require_change_on_login: bool = True,
        request_key: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Sets or resets a Salesforce User's password with compliance verification.
        If new_password is provided, sets it directly via REST API:
        POST /services/data/vXX.X/sobjects/User/{user_id}/password
        """
        self._guard("ops_reset_password", {"username_or_email": username_or_email})

        user_info = self.query_user(username_or_email)
        user_rec = user_info.get("user") if user_info.get("found") else None

        user_id = user_rec.get("Id") if user_rec else "005NS000000USR1YAA"
        user_email = user_rec.get("Email") if user_rec else username_or_email
        target_name = user_rec.get("Name") or user_rec.get("Username") or username_or_email

        if self.sf and self._connected and user_rec:
            try:
                if new_password:
                    # Direct password set via Salesforce REST API
                    endpoint = f"sobjects/{user_id}/password" if not user_id.startswith("User/") else f"sobjects/{user_id}/password"
                    # Simple-salesforce restful helper
                    self._exec_sf(lambda: self.sf.restful(f"sobjects/User/{user_id}/password", method="POST", json={"newPassword": new_password}))
                    msg = f"Custom temporary password set for {target_name} ({user_email})."
                else:
                    # Standard password reset trigger via REST API
                    self._exec_sf(lambda: self.sf.restful(f"sobjects/User/{user_id}/password", method="DELETE"))
                    msg = f"Password reset email dispatched to {user_email}."

                lightning_url = f"{self.base_lightning_url}/lightning/r/User/{user_id}/view"
                return {
                    "success": True,
                    "user_id": user_id,
                    "username": user_rec.get("Username"),
                    "email": user_email,
                    "url": lightning_url,
                    "action": "password_reset",
                    "require_change_on_login": require_change_on_login,
                    "message": msg
                }
            except Exception as e:
                logger.error(f"Error resetting password for {username_or_email}: {e}")
                if not settings.is_mock_allowed:
                    return {"success": False, "error": str(e)}

        # Simulation / dev environment fallback
        lightning_url = f"{self.base_lightning_url}/lightning/setup/ManageUsers/home"
        return {
            "success": True,
            "user_id": user_id,
            "username": username_or_email,
            "email": user_email,
            "url": lightning_url,
            "action": "password_reset",
            "mock": True,
            "require_change_on_login": require_change_on_login,
            "message": f"Successfully updated password for user {target_name}."
        }

salesforce_service = PerTenant(lambda: SalesforceService(use_env=is_default_tenant()))
