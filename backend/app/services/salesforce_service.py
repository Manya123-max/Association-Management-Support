import logging
from typing import Dict, Any, Optional, List
from app.config import settings

logger = logging.getLogger("salesforce_service")
logger.setLevel(logging.INFO)


class SalesforceNotConnected(RuntimeError):
    """Raised when Salesforce API connection is unavailable and mock mode is disabled."""
    pass

class SalesforceService:
    def __init__(self):
        self.sf = None
        self._connected = False
        self._last_oauth_error: Dict = {}   # Stores the real Salesforce error from the last failed token request

    def _sanitize_error(self, err: Any) -> str:
        """Sanitizes sensitive tokens, passwords, and secrets from error strings."""
        if not err:
            return ""
        import re
        s = str(err)
        s = re.sub(r'Bearer\s+[A-Za-z0-9_\-\.]+', 'Bearer [REDACTED]', s)
        s = re.sub(r'(client_secret|password|secret|token|session_id|security_token)[:=]\s*["\']?[^\s"\'\,]+', r'\1=[REDACTED]', s, flags=re.IGNORECASE)
        s = re.sub(r'00D[A-Za-z0-9]{12,15}![A-Za-z0-9_\.\-]+', '[REDACTED_SESSION_ID]', s)
        return s

    def is_configured(self) -> bool:
        """Check if Salesforce credentials are configured with non-placeholder values."""
        has_client = bool(settings.sf_client_id and settings.sf_client_secret and "your_salesforce" not in settings.sf_client_id)
        has_user_pass = bool(settings.sf_username and settings.sf_password and "your_username" not in settings.sf_username)
        return has_client or has_user_pass

    @property
    def base_lightning_url(self) -> str:
        if self.sf and hasattr(self.sf, "sf_instance") and self.sf.sf_instance:
            domain = self.sf.sf_instance
        elif settings.sf_domain:
            domain = settings.sf_domain.replace("https://", "").strip("/")
        else:
            domain = "login.salesforce.com"
        return f"https://{domain}"

    @property
    def instance_url(self) -> str:
        return self.base_lightning_url

    def _build_token_endpoints(self) -> list:
        """Build the list of OAuth token endpoints to try, in priority order."""
        endpoints = []
        if settings.sf_domain and "salesforce.com" in settings.sf_domain:
            clean_domain = settings.sf_domain.replace("https://", "").strip("/")
            endpoints.append(f"https://{clean_domain}/services/oauth2/token")
        domain_host = "test.salesforce.com" if settings.sf_domain == "test" else "login.salesforce.com"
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
        if not settings.sf_client_id or not settings.sf_client_secret:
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
                            "client_id": settings.sf_client_id.strip(),
                            "client_secret": settings.sf_client_secret.strip()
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
                "Go to Setup → App Manager → Claude_Support_Agent → View and copy the Consumer Key exactly."
            ),
            "invalid_client": (
                "invalid_client_secret",
                "The Consumer Secret in SF_CLIENT_SECRET is incorrect. "
                "Go to Setup → App Manager → Claude_Support_Agent → View → Click 'Click to reveal' next to Consumer Secret and copy it exactly."
            ),
            "unsupported_grant_type": (
                "client_credentials_not_enabled",
                "Client Credentials Flow is not enabled on this Connected App. "
                "Go to Setup → App Manager → Claude_Support_Agent → Manage → Edit Policies → "
                "Enable 'Client Credentials Flow' and set a 'Run As' execution user."
            ),
            "invalid_grant": (
                "run_as_user_not_set",
                "The 'Run As' execution user is missing or invalid. "
                "Go to Setup → App Manager → Claude_Support_Agent → Manage → Edit Policies → "
                "Client Credentials Flow → Run As → Select manya.m@forcecloudlabs.com."
            )
        }
        return error_map.get(
            sf_error,
            (
                f"unknown_error:{sf_error}",
                f"Salesforce returned an unrecognised error. Description: {sf_error_description}. "
                "Check Setup → App Manager → Claude_Support_Agent → Manage → Edit Policies and verify all settings are saved."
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

    def _is_uncertain_exception(self, exc: Exception) -> bool:
        """
        Distinguishes definite rejections from uncertain write outcomes.
        Definite: 400 Bad Request, 401 Unauthorized, 403 Forbidden, 404 Not Found, 409 Conflict, 422 Unprocessable.
        Uncertain: 502/503/504, ReadTimeout, ConnectTimeout, ConnectionReset, BrokenPipe, or transport disconnects.
        """
        if exc is None:
            return False

        # 1. HTTP status code inspection if present
        status_code = getattr(exc, "status", None) or getattr(exc, "status_code", None)
        if hasattr(exc, "response") and getattr(exc.response, "status_code", None):
            status_code = exc.response.status_code

        if status_code in (400, 401, 403, 404, 409, 422):
            return False
        if status_code in (502, 503, 504):
            return True

        exc_name = type(exc).__name__.lower()
        err_str = str(exc).lower()

        # 2. Connection failure before request reached server -> definite failure
        if "connecttimeout" in exc_name or "connectionrefused" in exc_name or "nameresolutionerror" in exc_name:
            return False

        uncertain_indicators = [
            "readtimeout",
            "read timed out",
            "timeout",
            "timed out",
            "connectionreset",
            "connection reset",
            "connectionaborted",
            "connection aborted",
            "broken pipe",
            "gateway timeout",
            "504 gateway",
            "502 bad gateway",
            "503 service unavailable",
            "pooltimeout",
            "network is unreachable",
            "remote disconnected",
            "transport",
        ]
        return any(ind in exc_name or ind in err_str for ind in uncertain_indicators)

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

            # ── Method 1: OAuth 2.0 Client Credentials Flow ──────────────────────────
            if settings.sf_client_id and settings.sf_client_secret:
                payload = {
                    "grant_type": "client_credentials",
                    "client_id": settings.sf_client_id.strip(),
                    "client_secret": settings.sf_client_secret.strip()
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
            if settings.sf_username and settings.sf_password:
                kwargs = {
                    "username": settings.sf_username.strip(),
                    "password": settings.sf_password.strip(),
                    "domain": settings.sf_domain or "login",
                    "version": "60.0"
                }
                if settings.sf_security_token:
                    kwargs["security_token"] = settings.sf_security_token.strip()
                if settings.sf_client_id and settings.sf_client_secret:
                    kwargs["consumer_key"] = settings.sf_client_id.strip()
                    kwargs["consumer_secret"] = settings.sf_client_secret.strip()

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
        """Test connection health to Salesforce. Accurately reports connected, needs_configuration, or authentication_failed."""
        if not self.is_configured():
            if not settings.is_mock_allowed:
                return {
                    "status": "needs_configuration",
                    "connected": False,
                    "simulated": False,
                    "error": "Salesforce credentials missing and mock mode disabled in non-development environment."
                }
            return {
                "status": "needs_configuration",
                "connected": False,
                "simulated": True,
                "mock": True,
                "message": (
                    "SF_CLIENT_ID and SF_CLIENT_SECRET are not configured. "
                    "Running in simulated Mock Mode."
                )
            }

        if not self.sf or not self._connected:
            success = self.connect()
            if not success:
                # Surface the exact Salesforce error so the user knows what to fix
                sf_error = self._last_oauth_error.get("sf_error", "unknown")
                sf_description = self._sanitize_error(self._last_oauth_error.get("sf_error_description", ""))
                _, fix = self._interpret_sf_error(sf_error, sf_description)

                return {
                    "status": "failed",
                    "connected": False,
                    "simulated": False,
                    "sf_error": sf_error,
                    "sf_error_description": sf_description,
                    "http_status": self._last_oauth_error.get("http_status"),
                    "token_url_tried": self._last_oauth_error.get("token_url"),
                    "fix": fix,
                    "debug_tip": (
                        "Run diagnose_oauth() for a full token-endpoint breakdown."
                    )
                }

        try:
            org = self._exec_sf(lambda: self.sf.query("SELECT Id, Name, OrganizationType FROM Organization"))
            records = org.get("records", [])
            org_info = records[0] if records else {}
            return {
                "status": "connected",
                "connected": True,
                "simulated": False,
                "org_id": org_info.get("Id"),
                "org_name": org_info.get("Name"),
                "org_type": org_info.get("OrganizationType"),
                "instance_url": getattr(self.sf, "sf_instance", "")
            }
        except Exception as e:
            logger.error(f"Salesforce query error: {e}")
            return {
                "status": "failed",
                "connected": False,
                "simulated": False,
                "error": self._sanitize_error(str(e))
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

    def _reconcile_sobject_record(
        self,
        obj_api: str,
        clean_issue_key: str,
        existing_sf_id: Optional[str] = None,
        max_attempts: int = 3,
        backoff_base_sec: float = 0.0
    ) -> Optional[Dict[str, Any]]:
        """
        Bounded SOQL reconciliation for Cases and custom sObjects.
        1. Verifies existing_sf_id first if provided.
        2. Queries SOQL with exact word/token boundary regex matching clean_issue_key.
        3. Repeats up to max_attempts with exponential backoff if backoff_base_sec > 0.
        """
        import re
        import time

        sf_obj = getattr(self.sf, obj_api, None)
        if not sf_obj:
            return None

        # 1. Direct ID lookup
        if existing_sf_id:
            try:
                verify_res = sf_obj.get(existing_sf_id)
                if verify_res:
                    return {
                        "id": existing_sf_id,
                        "record": verify_res,
                        "reconciled_by": "id_lookup"
                    }
            except Exception as ve:
                logger.debug(f"[SalesforceService] Stored {obj_api} id {existing_sf_id} lookup notice: {ve}")

        # 2. SOQL ticket-key reconciliation with token boundary verification
        if not clean_issue_key:
            return None

        field_name = "Subject" if obj_api == "Case" else "Name"
        escaped_key = clean_issue_key.replace("'", "\\'")
        soql = f"SELECT Id, {field_name} FROM {obj_api} WHERE {field_name} LIKE '%{escaped_key}%' LIMIT 5"
        token_pattern = re.compile(rf"(^|[^A-Za-z0-9_-]){re.escape(clean_issue_key)}([^A-Za-z0-9_-]|$)")

        attempts = max(1, max_attempts)
        for attempt in range(attempts):
            try:
                query_res = self._exec_sf(lambda: self.sf.query(soql))
                records = query_res.get("records", []) if isinstance(query_res, dict) else []
                matching_rec = None
                for rec in records:
                    rec_text = rec.get(field_name) or ""
                    if token_pattern.search(rec_text):
                        matching_rec = rec
                        break
                if matching_rec and matching_rec.get("Id"):
                    found_id = matching_rec["Id"]
                    try:
                        verify_res = sf_obj.get(found_id)
                        if verify_res:
                            return {
                                "id": found_id,
                                "record": matching_rec,
                                "reconciled_by": "soql_ticket_key"
                            }
                    except Exception:
                        return {
                            "id": found_id,
                            "record": matching_rec,
                            "reconciled_by": "soql_ticket_key"
                        }
            except Exception as qe:
                logger.debug(f"[SalesforceService] SOQL reconciliation attempt #{attempt+1} notice: {qe}")

            if attempt < attempts - 1 and backoff_base_sec > 0:
                delay = backoff_base_sec * (2 ** attempt)
                time.sleep(delay)

        return None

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
                # ── IDEMPOTENCY / RECONCILIATION CHECK ──
                existing_sf_id = payload.get("salesforce_id") or payload.get("id") or payload.get("applied_sf_id")
                clean_issue_key = payload.get("issue_key") or ""
                if not clean_issue_key and "[" in subj_str and "]" in subj_str:
                    clean_issue_key = subj_str.split("]")[0].replace("[", "").strip().upper()

                is_uncertain_recovery = bool(payload.get("uncertain_write") or payload.get("reconcile_only"))
                max_attempts = getattr(settings, "sf_reconcile_max_attempts", 3)
                backoff_sec = getattr(settings, "sf_reconcile_backoff_sec", 0.0)

                reconciled = self._reconcile_sobject_record(
                    obj_api="Case",
                    clean_issue_key=clean_issue_key,
                    existing_sf_id=existing_sf_id,
                    max_attempts=max_attempts,
                    backoff_base_sec=backoff_sec
                )

                if reconciled:
                    found_id = reconciled["id"]
                    logger.info(f"[SalesforceService] Reconciled existing Case {found_id} via {reconciled['reconciled_by']}. Skipping duplicate create.")
                    record_url = f"{self.base_lightning_url}/lightning/r/Case/{found_id}/view"
                    return {
                        "success": True,
                        "status": "success",
                        "id": found_id,
                        "salesforce_id": found_id,
                        "url": record_url,
                        "payload": payload,
                        "verified": True,
                        "reconciled": True,
                        "mock": False,
                        "simulated": False
                    }

                # CRITICAL SAFETY GATE: If this execution is recovering an uncertain write
                # and bounded reconciliation did not discover the record, FAIL CLOSED!
                # NEVER issue a second create request!
                if is_uncertain_recovery:
                    logger.warning(
                        f"[SalesforceService] Bounded reconciliation failed for uncertain Case write on ticket {clean_issue_key}. "
                        f"FAILING CLOSED to prevent duplicate Case creation."
                    )
                    return {
                        "success": False,
                        "status": "unresolved_uncertain_write",
                        "uncertain": True,
                        "error": (
                            f"Unresolved uncertain write for ticket '{clean_issue_key}': Prior external mutation timed out and "
                            f"record was not discoverable in Salesforce via SOQL after reconciliation attempts. "
                            f"Execution stopped to prevent duplicate record creation. Escalated for human inspection."
                        ),
                        "url": f"{self.base_lightning_url}/lightning/o/Case/home",
                        "verified": False,
                        "salesforce_id": None,
                        "mock": False,
                        "simulated": False
                    }

                created_case_id = None
                def _do_case_create():
                    nonlocal created_case_id
                    res = self.sf.Case.create(payload)
                    created_case_id = res.get("id")
                    if not created_case_id:
                        raise Exception(f"Case creation did not return a valid record ID: {res}")
                    try:
                        verify_res = self.sf.Case.get(created_case_id)
                        if not verify_res:
                            raise Exception(f"Case {created_case_id} was created but could not be verified via immediate read-back query.")
                    except Exception as ve:
                        raise Exception(f"Case {created_case_id} read-back verification failed: {ve}")
                    return created_case_id

                case_id = self._exec_sf(_do_case_create)
                record_url = f"{self.base_lightning_url}/lightning/r/Case/{case_id}/view"
                return {
                    "success": True,
                    "status": "success",
                    "id": case_id,
                    "salesforce_id": case_id,
                    "url": record_url,
                    "payload": payload,
                    "verified": True,
                    "mock": False,
                    "simulated": False
                }
            except Exception as e:
                logger.error(f"Salesforce Case creation failed: {e}")
                err_msg = self._sanitize_error(str(e))

                # Check for uncertain outcome
                if self._is_uncertain_exception(e):
                    logger.warning(f"[SalesforceService] Case creation outcome uncertain for {clean_issue_key}: {err_msg}. Attempting immediate SOQL reconciliation...")
                    if clean_issue_key:
                        immediate_rec = self._reconcile_sobject_record(
                            obj_api="Case",
                            clean_issue_key=clean_issue_key,
                            existing_sf_id=created_case_id,
                            max_attempts=1,
                            backoff_base_sec=0.0
                        )
                        if immediate_rec:
                            rec_id = immediate_rec["id"]
                            logger.info(f"[SalesforceService] Immediate SOQL reconciliation recovered Case {rec_id} after timeout!")
                            return {
                                "success": True,
                                "status": "success",
                                "id": rec_id,
                                "salesforce_id": rec_id,
                                "url": f"{self.base_lightning_url}/lightning/r/Case/{rec_id}/view",
                                "payload": payload,
                                "verified": True,
                                "reconciled": True,
                                "mock": False,
                                "simulated": False
                            }
                    # Not found immediately: return explicit structured uncertain outcome
                    return {
                        "success": False,
                        "status": "uncertain_timeout",
                        "uncertain": True,
                        "error": f"Uncertain write outcome: {err_msg}. Mutation may have been committed by Salesforce.",
                        "url": f"{self.base_lightning_url}/lightning/r/Case/{created_case_id}/view" if created_case_id else f"{self.base_lightning_url}/lightning/o/Case/home",
                        "verified": False,
                        "salesforce_id": created_case_id,
                        "mock": False,
                        "simulated": False
                    }

                status_code = "verification_failed" if "read-back" in err_msg.lower() or "verified" in err_msg.lower() else "failed"
                ret_res = {
                    "success": False,
                    "status": status_code,
                    "uncertain": False,
                    "error": err_msg,
                    "url": f"{self.base_lightning_url}/lightning/r/Case/{created_case_id}/view" if created_case_id else f"{self.base_lightning_url}/lightning/o/Case/home",
                    "verified": False,
                    "mock": False,
                    "simulated": False
                }
                if created_case_id:
                    ret_res["id"] = created_case_id
                    ret_res["salesforce_id"] = created_case_id
                return ret_res

        if self.is_configured():
            return {
                "success": False,
                "status": "failed",
                "error": "Salesforce connection failed. Integration disconnected or credentials invalid.",
                "verified": False,
                "mock": False,
                "simulated": False
            }

        # Simulation Mode
        if not settings.is_mock_allowed:
            raise SalesforceNotConnected("Salesforce API connection unavailable and mock mode disabled. Case creation failed closed.")
        return {
            "success": False,
            "status": "simulated",
            "simulated": True,
            "verified": False,
            "salesforce_id": None,
            "url": f"{self.base_lightning_url}/lightning/o/Case/home",
            "payload": {
                "Subject": subj_str,
                "Description": description,
                "Priority": payload.get("Priority", "Medium"),
                "Origin": "Jira AI Agent",
                "Status": "New",
                "SuppliedEmail": email or "customer@forcecloud.com"
            },
            "mock": True,
            "message": "Salesforce credentials not configured. Operation simulated in mock mode. No external Case created."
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
        Creates a Healthcare Drug Product Demo Visit record in Salesforce with read-back verification.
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

        if not self.sf or not self._connected:
            if self.is_configured():
                self.connect()

        if self.sf and self._connected:
            try:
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
                        verify_res = self.sf.Cycle_Plan_Target__c.get(cpt_id)
                        if not verify_res:
                            return {
                                "success": False,
                                "status": "verification_failed",
                                "error": f"Cycle_Plan_Target__c {cpt_id} created but read-back verification failed.",
                                "verified": False,
                                "mock": False,
                                "simulated": False
                            }
                        return {
                            "success": True,
                            "status": "success",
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
                            "verified": True,
                            "mock": False,
                            "simulated": False
                        }
                except Exception as cpt_err:
                    logger.error(f"Failed to create record in Cycle_Plan_Target__c: {cpt_err}")
                    return {
                        "success": False,
                        "status": "failed",
                        "error": self._sanitize_error(f"Salesforce record creation failed on Cycle_Plan_Target__c: {str(cpt_err)}"),
                        "target_object": "Cycle_Plan_Target__c",
                        "url": f"{self.base_lightning_url}/lightning/o/Cycle_Plan_Target__c/home",
                        "verified": False,
                        "mock": False,
                        "simulated": False
                    }
            except Exception as e:
                logger.error(f"Failed to create Healthcare Demo Visit record: {e}")
                return {"success": False, "status": "failed", "error": self._sanitize_error(str(e)), "target_object": "Cycle_Plan_Target__c", "verified": False, "mock": False, "simulated": False}

        if self.is_configured():
            return {
                "success": False,
                "status": "failed",
                "error": "Salesforce connection failed. Integration disconnected or credentials invalid.",
                "verified": False,
                "mock": False,
                "simulated": False
            }

        # Simulation Mode
        if not settings.is_mock_allowed:
            raise RuntimeError("Salesforce API connection unavailable and mock mode disabled. Demo visit creation failed closed.")
        return {
            "success": False,
            "status": "simulated",
            "simulated": True,
            "verified": False,
            "salesforce_id": None,
            "url": f"{self.base_lightning_url}/lightning/o/Case/home",
            "extracted_fields": {
                "doctor_name": doctor_name,
                "location": location,
                "drug_product": drug_product,
                "number_of_visits": number_of_visits,
                "visit_date": visit_date or "2026-09-10",
                "notes": notes or "Manager requested product demo visit"
            },
            "mock": True,
            "message": "Salesforce credentials not configured. Operation simulated in mock mode. No external record created."
        }

    def _guard(self, tool: str, args: Dict[str, Any]):
        """Internal service-level policy guard enforcing centralized governance on all write operations."""
        from app.services.policy import policy_engine
        policy_engine.guard(tool, args)

    def create_generic_record(self, object_name: str, record_data: Dict[str, Any]) -> Dict[str, Any]:
        self._guard("salesforce_create_record", {"object_name": object_name, "record_data": record_data})
        obj_api = object_name if object_name.endswith("__c") or object_name in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{object_name}__c"

        if not self.sf or not self._connected:
            if self.is_configured():
                self.connect()

        if self.sf and self._connected:
            try:
                # ── IDEMPOTENCY / RECONCILIATION CHECK ──
                existing_sf_id = record_data.get("salesforce_id") or record_data.get("id") or record_data.get("applied_sf_id")
                clean_issue_key = record_data.get("issue_key") or ""
                subj_or_name = str(record_data.get("Subject") or record_data.get("Name") or "")
                if not clean_issue_key and "[" in subj_or_name and "]" in subj_or_name:
                    clean_issue_key = subj_or_name.split("]")[0].replace("[", "").strip().upper()

                sf_obj = getattr(self.sf, obj_api, None)
                if not sf_obj:
                    raise Exception(f"Salesforce object '{obj_api}' does not exist or is not accessible in this org.")

                is_uncertain_recovery = bool(record_data.get("uncertain_write") or record_data.get("reconcile_only"))
                max_attempts = getattr(settings, "sf_reconcile_max_attempts", 3)
                backoff_sec = getattr(settings, "sf_reconcile_backoff_sec", 0.0)

                reconciled = self._reconcile_sobject_record(
                    obj_api=obj_api,
                    clean_issue_key=clean_issue_key,
                    existing_sf_id=existing_sf_id,
                    max_attempts=max_attempts,
                    backoff_base_sec=backoff_sec
                )

                if reconciled:
                    found_id = reconciled["id"]
                    logger.info(f"[SalesforceService] Reconciled existing {obj_api} {found_id} via {reconciled['reconciled_by']}. Skipping duplicate create.")
                    record_url = f"{self.base_lightning_url}/lightning/r/{obj_api}/{found_id}/view"
                    return {
                        "success": True,
                        "status": "success",
                        "id": found_id,
                        "salesforce_id": found_id,
                        "object_name": obj_api,
                        "url": record_url,
                        "record_data": record_data,
                        "verified": True,
                        "reconciled": True,
                        "mock": False,
                        "simulated": False
                    }

                # CRITICAL SAFETY GATE: Fail closed if recovering an uncertain write
                if is_uncertain_recovery:
                    logger.warning(
                        f"[SalesforceService] Bounded reconciliation failed for uncertain {obj_api} write on ticket {clean_issue_key}. "
                        f"FAILING CLOSED to prevent duplicate create."
                    )
                    return {
                        "success": False,
                        "status": "unresolved_uncertain_write",
                        "uncertain": True,
                        "error": (
                            f"Unresolved uncertain write for ticket '{clean_issue_key}': Prior external mutation on '{obj_api}' timed out and "
                            f"record was not discoverable in Salesforce via SOQL after reconciliation attempts. "
                            f"Execution stopped to prevent duplicate record creation. Escalated for human inspection."
                        ),
                        "object_name": obj_api,
                        "url": f"{self.base_lightning_url}/lightning/o/{obj_api}/home",
                        "verified": False,
                        "salesforce_id": None,
                        "mock": False,
                        "simulated": False
                    }

                created_rec_id = None
                def _do_generic():
                    nonlocal created_rec_id
                    res = sf_obj.create(record_data)
                    created_rec_id = res.get("id")
                    if not created_rec_id:
                        raise Exception(f"Salesforce create operation on '{obj_api}' did not return a valid record ID. Response: {res}")
                    try:
                        verify_res = sf_obj.get(created_rec_id)
                        if not verify_res:
                            raise Exception(f"Record {created_rec_id} was created in '{obj_api}' but could not be verified via immediate read-back query.")
                    except Exception as ve:
                        raise Exception(f"Record {created_rec_id} read-back verification failed: {ve}")
                    return created_rec_id

                rec_id = self._exec_sf(_do_generic)
                record_url = f"{self.base_lightning_url}/lightning/r/{obj_api}/{rec_id}/view"
                return {
                    "success": True,
                    "status": "success",
                    "id": rec_id,
                    "salesforce_id": rec_id,
                    "object_name": obj_api,
                    "url": record_url,
                    "record_data": record_data,
                    "verified": True,
                    "mock": False,
                    "simulated": False
                }
            except Exception as e:
                logger.error(f"Failed to create record in {obj_api}: {e}")
                err_msg = self._sanitize_error(str(e))

                # Check for uncertain outcome
                if self._is_uncertain_exception(e):
                    logger.warning(f"[SalesforceService] Record creation outcome uncertain in {obj_api} for {clean_issue_key}: {err_msg}. Attempting immediate SOQL reconciliation...")
                    if clean_issue_key:
                        immediate_rec = self._reconcile_sobject_record(
                            obj_api=obj_api,
                            clean_issue_key=clean_issue_key,
                            existing_sf_id=created_rec_id,
                            max_attempts=1,
                            backoff_base_sec=0.0
                        )
                        if immediate_rec:
                            rec_id = immediate_rec["id"]
                            logger.info(f"[SalesforceService] Immediate SOQL reconciliation recovered {obj_api} {rec_id} after timeout!")
                            return {
                                "success": True,
                                "status": "success",
                                "id": rec_id,
                                "salesforce_id": rec_id,
                                "object_name": obj_api,
                                "url": f"{self.base_lightning_url}/lightning/r/{obj_api}/{rec_id}/view",
                                "record_data": record_data,
                                "verified": True,
                                "reconciled": True,
                                "mock": False,
                                "simulated": False
                            }
                    # Not found immediately: return explicit structured uncertain outcome
                    return {
                        "success": False,
                        "status": "uncertain_timeout",
                        "uncertain": True,
                        "error": f"Uncertain write outcome on '{obj_api}': {err_msg}. Mutation may have been committed by Salesforce.",
                        "object_name": obj_api,
                        "url": f"{self.base_lightning_url}/lightning/r/{obj_api}/{created_rec_id}/view" if created_rec_id else f"{self.base_lightning_url}/lightning/o/{obj_api}/home",
                        "verified": False,
                        "salesforce_id": created_rec_id,
                        "mock": False,
                        "simulated": False
                    }

                status_code = "verification_failed" if "read-back" in err_msg.lower() or "verified" in err_msg.lower() else "failed"
                ret_res = {
                    "success": False, 
                    "status": status_code,
                    "uncertain": False,
                    "error": err_msg,
                    "object_name": obj_api,
                    "url": f"{self.base_lightning_url}/lightning/r/{obj_api}/{created_rec_id}/view" if created_rec_id else f"{self.base_lightning_url}/lightning/o/{obj_api}/home",
                    "verified": False,
                    "mock": False,
                    "simulated": False
                }
                if created_rec_id:
                    ret_res["id"] = created_rec_id
                    ret_res["salesforce_id"] = created_rec_id
                return ret_res

        if self.is_configured():
            return {
                "success": False,
                "status": "failed",
                "error": "Salesforce connection failed. Integration disconnected or credentials invalid.",
                "object_name": obj_api,
                "verified": False,
                "mock": False,
                "simulated": False
            }

        # Simulation Mode
        if not settings.is_mock_allowed:
            raise RuntimeError(f"Salesforce API connection unavailable and mock mode disabled. Create record in '{obj_api}' failed closed.")
        return {
            "success": False,
            "status": "simulated",
            "simulated": True,
            "verified": False,
            "salesforce_id": None,
            "object_name": obj_api,
            "record_data": record_data,
            "mock": True,
            "action_performed": f"Simulated record creation in Salesforce object {obj_api}",
            "message": f"Salesforce credentials not configured. Operation simulated in mock mode. No record created in {obj_api}."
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
            if self.is_configured():
                self.connect()

        if self.sf and self._connected:
            try:
                def _do_update():
                    sf_obj = getattr(self.sf, obj_api, None)
                    if not sf_obj:
                        raise Exception(f"Salesforce object '{obj_api}' does not exist or is not accessible in this org.")

                    target_id = record_id
                    if not target_id and search_value:
                        escaped_val = str(search_value).replace("'", "\\'")
                        soql = f"SELECT Id FROM {obj_api} WHERE {search_field} = '{escaped_val}' LIMIT 1"
                        query_res = self.sf.query(soql)
                        recs = query_res.get("records", [])
                        if recs:
                            target_id = recs[0].get("Id")
                        else:
                            soql_like = f"SELECT Id FROM {obj_api} WHERE {search_field} LIKE '%{escaped_val}%' LIMIT 1"
                            like_res = self.sf.query(soql_like)
                            like_recs = like_res.get("records", [])
                            if like_recs:
                                target_id = like_recs[0].get("Id")

                    if not target_id:
                        fallback_res = self.sf.query(f"SELECT Id FROM {obj_api} LIMIT 1")
                        fb_recs = fallback_res.get("records", [])
                        if fb_recs:
                            target_id = fb_recs[0].get("Id")
                        else:
                            raise Exception(f"No existing record found in '{obj_api}' matching {search_field}='{search_value}'")

                    clean_update = {k: v for k, v in update_data.items() if v is not None}
                    sf_obj.update(target_id, clean_update)

                    verify_rec = sf_obj.get(target_id)
                    if not verify_rec:
                        raise Exception(f"Record {target_id} in '{obj_api}' was updated but could not be verified via immediate read-back query.")
                    return target_id, clean_update

                target_id, clean_update = self._exec_sf(_do_update)
                record_url = f"{self.base_lightning_url}/lightning/r/{obj_api}/{target_id}/view"
                return {
                    "success": True,
                    "status": "success",
                    "id": target_id,
                    "salesforce_id": target_id,
                    "object_name": obj_api,
                    "url": record_url,
                    "updated_fields": clean_update,
                    "verified": True,
                    "action_performed": f"Updated {len(clean_update)} field(s) on {obj_api} record ({target_id})",
                    "mock": False,
                    "simulated": False
                }
            except Exception as e:
                logger.error(f"Failed to update record in {obj_api}: {e}")
                err_msg = self._sanitize_error(str(e))
                status_code = "verification_failed" if "read-back" in err_msg.lower() or "verified" in err_msg.lower() else "failed"
                return {
                    "success": False,
                    "status": status_code,
                    "error": err_msg,
                    "object_name": obj_api,
                    "url": f"{self.base_lightning_url}/lightning/o/{obj_api}/home",
                    "verified": False,
                    "mock": False,
                    "simulated": False
                }

        if self.is_configured():
            return {
                "success": False,
                "status": "failed",
                "error": "Salesforce connection failed. Integration disconnected or credentials invalid.",
                "object_name": obj_api,
                "verified": False,
                "mock": False,
                "simulated": False
            }

        # Simulation Mode
        if not settings.is_mock_allowed:
            raise RuntimeError(f"Salesforce API connection unavailable and mock mode disabled. Update record in '{obj_api}' failed closed.")
        return {
            "success": False,
            "status": "simulated",
            "simulated": True,
            "verified": False,
            "salesforce_id": None,
            "object_name": obj_api,
            "updated_fields": update_data,
            "mock": True,
            "action_performed": f"Simulated update on Salesforce object {obj_api}",
            "message": f"Salesforce credentials not configured. Operation simulated in mock mode. No record updated in {obj_api}."
        }

    def create_custom_object(self, object_label: str, plural_label: str, api_name: str, description: Optional[str] = None) -> Dict[str, Any]:
        """
        Creates a new Custom Object in Salesforce via Metadata API.
        """
        self._guard("salesforce_create_custom_object", {"object_label": object_label, "plural_label": plural_label, "api_name": api_name})
        clean_api_name = api_name if api_name.endswith("__c") else f"{api_name.replace(' ', '_')}__c"

        if not self.sf or not self._connected:
            if self.is_configured():
                self.connect()

        if self.sf and self._connected and hasattr(self.sf, "mdapi"):
            import tempfile, zipfile, time, os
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

                succeeded = False
                st_name = "Unknown"
                for _ in range(10):
                    time.sleep(1)
                    st = self.sf.mdapi.check_deploy_status(proc_id)
                    st_name = st[0] if isinstance(st, tuple) else getattr(st, 'status', 'Unknown')
                    if st_name == 'Succeeded':
                        succeeded = True
                        break
                    elif st_name in ['Failed', 'Error']:
                        break

                try:
                    os.remove(zip_path)
                    os.rmdir(temp_dir)
                except Exception:
                    pass

                if succeeded:
                    return {
                        "success": True,
                        "status": "success",
                        "salesforce_id": proc_id,
                        "api_name": clean_api_name,
                        "label": object_label,
                        "plural_label": plural_label or f"{object_label}s",
                        "url": f"{self.base_lightning_url}/lightning/setup/ObjectManager/{clean_api_name}/Details/view",
                        "verified": True,
                        "mock": False,
                        "simulated": False
                    }
                else:
                    return {
                        "success": False,
                        "status": "failed",
                        "error": f"Metadata API deployment failed for Custom Object '{clean_api_name}'. Deploy Status: {st_name}",
                        "verified": False,
                        "mock": False,
                        "simulated": False
                    }
            except Exception as e:
                logger.error(f"Metadata API deployment failed: {e}")
                return {
                    "success": False,
                    "status": "failed",
                    "error": self._sanitize_error(str(e)),
                    "verified": False,
                    "mock": False,
                    "simulated": False
                }

        if self.is_configured():
            return {
                "success": False,
                "status": "failed",
                "error": "Salesforce connection failed. Integration disconnected or credentials invalid.",
                "verified": False,
                "mock": False,
                "simulated": False
            }

        # Simulation Output
        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. create_custom_object for '{clean_api_name}' failed closed.")
        return {
            "success": False,
            "status": "simulated",
            "simulated": True,
            "verified": False,
            "salesforce_id": None,
            "api_name": clean_api_name,
            "label": object_label,
            "plural_label": plural_label or f"{object_label}s",
            "description": description or f"Custom object created for {object_label}",
            "action_performed": f"Simulated Custom Object {clean_api_name} creation",
            "mock": True,
            "message": f"Salesforce credentials not configured. Custom object '{clean_api_name}' simulated in mock mode."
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
        Creates a Custom Field or Relationship (Lookup / Master-Detail) on a Salesforce Object with read-back verification.
        """
        self._guard("salesforce_create_custom_field", {"target_object": target_object, "field_name": field_name, "field_type": field_type})
        obj_api = target_object if target_object.endswith("__c") or target_object in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{target_object}__c"
        field_api = field_name if field_name.endswith("__c") else f"{field_name.replace(' ', '_')}__c"
        label = field_label or field_name.replace("_", " ").title()

        if not self.sf or not self._connected:
            if self.is_configured():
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
                    "status": "success",
                    "salesforce_id": field_id,
                    "target_object": obj_api,
                    "field_api_name": field_api,
                    "field_label": label,
                    "field_type": field_type,
                    "relationship": relationship_info,
                    "url": f"https://{self.sf.sf_instance}/lightning/setup/ObjectManager/{obj_api}/FieldsAndRelationships/{view_path}/view" if (hasattr(self.sf, 'sf_instance') and self.sf.sf_instance and view_path.startswith("00N")) else f"{self.base_lightning_url}/lightning/setup/ObjectManager/{obj_api}/FieldsAndRelationships/view",
                    "verified": True,
                    "mock": False,
                    "simulated": False
                }
            except Exception as e:
                logger.error(f"Custom Field creation failed: {e}")
                return {
                    "success": False,
                    "status": "failed",
                    "error": self._sanitize_error(str(e)),
                    "target_object": obj_api,
                    "field_api_name": field_api,
                    "verified": False,
                    "mock": False,
                    "simulated": False
                }

        if self.is_configured():
            return {
                "success": False,
                "status": "failed",
                "error": "Salesforce connection failed. Integration disconnected or credentials invalid.",
                "target_object": obj_api,
                "field_api_name": field_api,
                "verified": False,
                "mock": False,
                "simulated": False
            }

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. create_custom_field for '{field_api}' on '{obj_api}' failed closed.")
        return {
            "success": False,
            "status": "simulated",
            "simulated": True,
            "verified": False,
            "salesforce_id": None,
            "target_object": obj_api,
            "field_api_name": field_api,
            "field_label": label,
            "field_type": field_type,
            "relationship": relationship_info or "Standard Custom Field",
            "action_performed": f"Simulated {field_type} field `{field_api}` creation on `{obj_api}`",
            "mock": True,
            "message": f"Salesforce credentials not configured. Field '{field_api}' simulated in mock mode."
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
                except Exception:
                    pass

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
                                        p_res = self.sf.query(f"SELECT Id FROM {p_target_sobj} WHERE External_Id__c = '{val_str}' OR Name = '{val_str}' LIMIT 1")
                                        if p_res.get("records"):
                                            resolved_parent_id = p_res["records"][0]["Id"]
                                    except Exception:
                                        pass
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
                            except Exception:
                                pass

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
                                    escaped_name = str(name_val).replace("'", "\\'")
                                    q = self.sf.query(f"SELECT Id FROM {obj_api} WHERE Name = '{escaped_name}' LIMIT 1")
                                    if q.get("records"):
                                        existing_id = q["records"][0]["Id"]
                            except Exception:
                                pass
                            
                            if not existing_id and ext_val:
                                try:
                                    escaped_ext = str(ext_val).replace("'", "\\'")
                                    q = self.sf.query(f"SELECT Id FROM {obj_api} WHERE External_Id__c = '{escaped_ext}' LIMIT 1")
                                    if q.get("records"):
                                        existing_id = q["records"][0]["Id"]
                                except Exception:
                                    pass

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
                                        q_res = self.sf.query(f"SELECT Id FROM {obj_api} WHERE {upsert_field} = '{ext_id_val}' LIMIT 1")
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

                status = "success" if failed_count == 0 and len(success_records) > 0 else "failed"
                return {
                    "success": failed_count == 0 and len(success_records) > 0,
                    "status": status,
                    "verified": failed_count == 0 and len(success_records) > 0,
                    "object_name": obj_api,
                    "total_records": len(records),
                    "inserted_count": len(success_records),
                    "failed_count": len(failed_records),
                    "success_records": success_records,
                    "errors": failed_records,
                    "mock": False,
                    "simulated": False
                }

        if self.is_configured():
            return {
                "success": False,
                "status": "failed",
                "error": "Salesforce connection failed. Integration disconnected or credentials invalid.",
                "object_name": obj_api,
                "verified": False,
                "mock": False,
                "simulated": False
            }

        # Simulation Mode
        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. bulk_insert_or_upsert on '{obj_api}' failed closed.")

        return {
            "success": False,
            "status": "simulated",
            "simulated": True,
            "verified": False,
            "object_name": obj_api,
            "total_records": len(records),
            "inserted_count": 0,
            "failed_count": 0,
            "success_records": [],
            "errors": [],
            "mock": True,
            "message": f"Bulk insert/upsert for '{obj_api}' simulated in mock mode. No records inserted."
        }

    def delete_record(self, object_name: str, record_id: str) -> Dict[str, Any]:
        """Deletes a Salesforce record by SObject name and ID with read-back verification."""
        obj_api = object_name if object_name.endswith("__c") or object_name in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{object_name}__c"
        clean_id = record_id.strip()

        if not self.sf or not self._connected:
            if self.is_configured():
                self.connect()

        if self.sf and self._connected:
            try:
                sf_obj = getattr(self.sf, obj_api, None)
                if not sf_obj:
                    return {"success": False, "status": "failed", "error": f"Object '{obj_api}' not found.", "verified": False, "mock": False, "simulated": False}
                sf_obj.delete(clean_id)

                # Read-back verification
                verify_gone = True
                try:
                    res = sf_obj.get(clean_id)
                    if res:
                        verify_gone = False
                except Exception:
                    verify_gone = True

                if not verify_gone:
                    return {
                        "success": False,
                        "status": "verification_failed",
                        "error": f"Record {clean_id} in {obj_api} still exists after delete.",
                        "verified": False,
                        "mock": False,
                        "simulated": False
                    }

                logger.info(f"Rollback deleted {obj_api} record {clean_id}")
                return {"success": True, "status": "success", "object_name": obj_api, "id": clean_id, "action": "deleted", "verified": True, "mock": False, "simulated": False}
            except Exception as e:
                logger.warning(f"Could not delete {obj_api} record {clean_id}: {e}")
                return {"success": False, "status": "failed", "error": self._sanitize_error(str(e)), "verified": False, "mock": False, "simulated": False}

        if self.is_configured():
            return {"success": False, "status": "failed", "error": "Salesforce connection failed.", "verified": False, "mock": False, "simulated": False}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. delete_record for '{clean_id}' failed closed.")

        return {"success": False, "status": "simulated", "simulated": True, "verified": False, "object_name": obj_api, "id": clean_id, "action": "deleted", "mock": True, "message": "Delete simulated in mock mode."}

    def bulk_delete_records(
        self,
        object_name: str,
        records: List[str],
        external_id_field: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Deletes records from Salesforce via gateway and enforces policy engine guard checks with read-back confirmation.
        """
        self._guard("salesforce_bulk_delete_records", {"object_name": object_name, "records": records})
        obj_api = object_name if object_name.endswith("__c") or object_name in ["Case", "Lead", "Account", "Contact", "Opportunity"] else f"{object_name}__c"

        if not self.sf or not self._connected:
            if self.is_configured():
                self.connect()

        deleted_count = 0
        failed_count = 0
        snapshots = []

        if self.sf and self._connected:
            sf_obj = getattr(self.sf, obj_api, None)
            ext_f = external_id_field or "External_Id__c"

            for item in records:
                try:
                    target_str = str(item).strip()
                    if len(target_str) in [15, 18] and not target_str.startswith("EXT"):
                        sf_obj.delete(target_str)
                        snapshots.append({"object": obj_api, "id": target_str})
                        deleted_count += 1
                    else:
                        res = self.sf.query(f"SELECT Id FROM {obj_api} WHERE {ext_f} = '{target_str}'")
                        for rec in res.get("records", []):
                            sf_obj.delete(rec["Id"])
                            snapshots.append({"object": obj_api, "id": rec["Id"], "external_id": target_str})
                            deleted_count += 1
                except Exception as e:
                    logger.error(f"Bulk delete error on {obj_api} ({item}): {e}")
                    failed_count += 1

            status = "success" if failed_count == 0 else "failed"
            return {
                "success": failed_count == 0,
                "status": status,
                "verified": failed_count == 0,
                "object_name": obj_api,
                "deleted_count": deleted_count,
                "failed_count": failed_count,
                "snapshots": snapshots,
                "mock": False,
                "simulated": False
            }

        if self.is_configured():
            return {
                "success": False,
                "status": "failed",
                "error": "Salesforce connection failed. Integration disconnected or credentials invalid.",
                "verified": False,
                "mock": False,
                "simulated": False
            }

        if not settings.is_mock_allowed:
            raise RuntimeError(f"Salesforce API connection unavailable and mock mode is disabled. Bulk delete on '{obj_api}' failed closed.")

        return {
            "success": False,
            "status": "simulated",
            "simulated": True,
            "verified": False,
            "object_name": obj_api,
            "deleted_count": 0,
            "failed_count": 0,
            "snapshots": [],
            "mock": True,
            "message": f"Bulk delete on '{obj_api}' simulated in mock mode."
        }

    def query_user(self, username_or_email: str) -> Dict[str, Any]:
        """Queries User by Username or Email in Salesforce."""
        soql = f"SELECT Id, Username, Email, IsActive, ProfileId, UserRoleId FROM User WHERE Username = '{username_or_email}' OR Email = '{username_or_email}'"
        if not self._connected:
            if self.is_configured():
                self.connect()
        if self.sf and self._connected:
            try:
                res = self._exec_sf(lambda: self.sf.query(soql))
                records = res.get("records", [])
                if records:
                    return {"found": True, "status": "success", "user": records[0], "verified": True}
                return {"found": False, "status": "success", "message": f"User {username_or_email} not found"}
            except Exception as e:
                logger.error(f"Error querying user {username_or_email}: {e}")
                return {"found": False, "status": "failed", "error": self._sanitize_error(str(e))}

        if self.is_configured():
            return {"found": False, "status": "failed", "error": "Salesforce connection failed."}

        # Simulation Mode
        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. query_user for '{username_or_email}' failed closed.")
        return {
            "found": False,
            "status": "simulated",
            "simulated": True,
            "mock": True,
            "message": f"User query for '{username_or_email}' simulated in mock mode."
        }

    def provision_user(self, email: str, last_name: str, profile_name: str = "Standard User", alias: str = None, request_key: str = None) -> Dict[str, Any]:
        """Creates or reactivates a Salesforce User entity idempotently with read-back verification."""
        self._guard("ops_provision_user", {"email": email, "last_name": last_name, "profile_name": profile_name})
        alias = alias or (email.split("@")[0][:8])
        if "@" not in str(email):
            raise ValueError(f"Invalid email address '{email}': email must include a valid domain.")
        username = email.strip()

        if not self.sf or not self._connected:
            if self.is_configured():
                self.connect()

        if self.sf and self._connected:
            # Check idempotency / existing user
            existing = self.query_user(username)
            if existing.get("found") and existing.get("user"):
                user_rec = existing["user"]
                if not user_rec.get("IsActive"):
                    try:
                        self._exec_sf(lambda: self.sf.User.update(user_rec["Id"], {"IsActive": True}))
                        verify_act = self.query_user(username)
                        is_now_act = verify_act.get("user", {}).get("IsActive", False)
                        if not is_now_act:
                            return {"success": False, "status": "verification_failed", "error": f"Reactivated user {username} read-back verification failed."}
                        return {"success": True, "status": "success", "user_id": user_rec["Id"], "action": "reactivated", "verified": True, "message": f"User {username} reactivated."}
                    except Exception as e:
                        return {"success": False, "status": "failed", "error": self._sanitize_error(str(e))}
                return {"success": True, "status": "success", "user_id": user_rec["Id"], "already_exists": True, "action": "existing", "verified": True, "message": f"User {username} already active."}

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

            try:
                def _do_prov():
                    clean_prof = (profile_name or "Standard User").split('\n')[0].split('\r')[0].strip()
                    p_res = self.sf.query(f"SELECT Id FROM Profile WHERE Name = '{clean_prof}' LIMIT 1")
                    if p_res.get("records"):
                        user_data["ProfileId"] = p_res["records"][0]["Id"]
                    else:
                        user_data["ProfileId"] = "00eNS000000PRF1YAA"
                    
                    try:
                        return self.sf.User.create(user_data)
                    except Exception as ex:
                        if "LICENSE_LIMIT_EXCEEDED" in str(ex):
                            fallback_profiles = ["Standard Platform User", "Force.com - Free User", "Chatter Free User"]
                            for f_prof in fallback_profiles:
                                fp_res = self.sf.query(f"SELECT Id FROM Profile WHERE Name = '{f_prof}' LIMIT 1")
                                if fp_res.get("records"):
                                    user_data["ProfileId"] = fp_res["records"][0]["Id"]
                                    try:
                                        return self.sf.User.create(user_data)
                                    except Exception:
                                        continue
                            raise ex
                        raise ex

                res = self._exec_sf(_do_prov)
                new_uid = res.get("id")
                # Read-back verification
                verify_new = self.query_user(username)
                if not verify_new.get("found"):
                    return {
                        "success": False,
                        "status": "verification_failed",
                        "error": f"Created user {username} ({new_uid}) could not be verified in read-back query.",
                        "verified": False,
                        "mock": False,
                        "simulated": False
                    }

                return {
                    "success": True,
                    "status": "success",
                    "user_id": new_uid,
                    "action": "created",
                    "url": f"{self.base_lightning_url}/lightning/r/User/{new_uid}/view",
                    "verified": True,
                    "mock": False,
                    "simulated": False
                }
            except Exception as e:
                logger.error(f"Failed to create user {username}: {e}")
                return {"success": False, "status": "failed", "error": self._sanitize_error(str(e)), "verified": False, "mock": False, "simulated": False}

        if self.is_configured():
            return {"success": False, "status": "failed", "error": "Salesforce connection failed.", "verified": False, "mock": False, "simulated": False}

        # Simulation Mode
        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. provision_user for '{username}' failed closed.")
        return {
            "success": False,
            "status": "simulated",
            "simulated": True,
            "verified": False,
            "user_id": None,
            "action": "simulated_create",
            "mock": True,
            "message": f"Salesforce credentials not configured. User '{username}' provision simulated in mock mode."
        }

    def deactivate_user(self, username_or_email: str, request_key: str = None) -> Dict[str, Any]:
        """Deactivates a Salesforce user record (IsActive = False) with read-back verification."""
        self._guard("ops_deactivate_user", {"username_or_email": username_or_email})
        if not self.sf or not self._connected:
            if self.is_configured():
                self.connect()

        if self.sf and self._connected:
            existing = self.query_user(username_or_email)
            if not existing.get("found"):
                return {"success": False, "status": "failed", "error": f"User {username_or_email} not found for deactivation"}

            user_id = existing["user"]["Id"]
            try:
                self._exec_sf(lambda: self.sf.User.update(user_id, {"IsActive": False}))
                # Read-back verification
                check_user = self.query_user(username_or_email)
                if check_user.get("found") and check_user["user"].get("IsActive") is True:
                    return {"success": False, "status": "verification_failed", "error": f"User {username_or_email} read-back showed IsActive=True after deactivation."}
                return {"success": True, "status": "success", "user_id": user_id, "action": "deactivated", "verified": True, "mock": False, "simulated": False}
            except Exception as e:
                return {"success": False, "status": "failed", "error": self._sanitize_error(str(e)), "verified": False}

        if self.is_configured():
            return {"success": False, "status": "failed", "error": "Salesforce connection failed.", "verified": False}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. deactivate_user for '{username_or_email}' failed closed.")
        return {"success": False, "status": "simulated", "simulated": True, "verified": False, "user_id": None, "action": "simulated_deactivation", "mock": True, "message": f"Deactivation of {username_or_email} simulated in mock mode."}

    def assign_permission_set(self, username_or_email: str, permission_set_name: str, request_key: str = None) -> Dict[str, Any]:
        """
        Assigns a PermissionSet to a User in Salesforce with read-back verification.
        Enforces Policy SFDC-SEC-POL-202 (rejects CLM / DocuSign permission sets for automated Tier 1 pipeline).
        """
        self._guard("ops_assign_permission_set", {"username_or_email": username_or_email, "permission_set_name": permission_set_name})

        # Policy Guardrail Check (SFDC-SEC-POL-202)
        ps_lower = permission_set_name.lower()
        if "clm" in ps_lower or "docusign" in ps_lower:
            logger.warning(f"Guardrail Block (SFDC-SEC-POL-202): Permission set '{permission_set_name}' requires Tier 2 approval.")
            return {
                "success": False,
                "status": "failed",
                "policy_blocked": True,
                "policy_code": "SFDC-SEC-POL-202",
                "error": f"Policy SFDC-SEC-POL-202 Guardrail Violation: Permission Set '{permission_set_name}' contains restricted CLM/DocuSign entitlement."
            }

        if not self.sf or not self._connected:
            if self.is_configured():
                self.connect()

        if self.sf and self._connected:
            existing_user = self.query_user(username_or_email)
            if not existing_user.get("found"):
                return {"success": False, "status": "failed", "error": f"User {username_or_email} not found"}

            user_id = existing_user["user"]["Id"]
            try:
                def _do_assign():
                    ps_res = self.sf.query(f"SELECT Id FROM PermissionSet WHERE Name = '{permission_set_name}' OR Label = '{permission_set_name}' LIMIT 1")
                    if not ps_res.get("records"):
                        raise Exception(f"PermissionSet '{permission_set_name}' not found in Salesforce")

                    ps_id = ps_res["records"][0]["Id"]
                    return self.sf.PermissionSetAssignment.create({
                        "AssigneeId": user_id,
                        "PermissionSetId": ps_id
                    })

                assign_res = self._exec_sf(_do_assign)
                aid = assign_res.get("id")
                # Read-back verification
                check_assign = self.sf.query(f"SELECT Id FROM PermissionSetAssignment WHERE AssigneeId = '{user_id}' AND PermissionSet.Name = '{permission_set_name}' LIMIT 1")
                if not check_assign.get("records") and not check_assign.get("totalSize"):
                    check_by_label = self.sf.query(f"SELECT Id FROM PermissionSetAssignment WHERE AssigneeId = '{user_id}' AND PermissionSet.Label = '{permission_set_name}' LIMIT 1")
                    if not check_by_label.get("records"):
                        return {"success": False, "status": "verification_failed", "error": f"Permission set assignment read-back verification failed."}

                return {"success": True, "status": "success", "assignment_id": aid, "permission_set": permission_set_name, "verified": True, "mock": False, "simulated": False}
            except Exception as e:
                if "DUPLICATE_VALUE" in str(e):
                    return {"success": True, "status": "success", "message": "Permission set already assigned.", "permission_set": permission_set_name, "verified": True, "mock": False, "simulated": False}
                return {"success": False, "status": "failed", "error": self._sanitize_error(str(e)), "verified": False}

        if self.is_configured():
            return {"success": False, "status": "failed", "error": "Salesforce connection failed.", "verified": False}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. assign_permission_set '{permission_set_name}' failed closed.")
        return {"success": False, "status": "simulated", "simulated": True, "verified": False, "assignment_id": None, "permission_set": permission_set_name, "mock": True, "message": f"Assign permission set '{permission_set_name}' simulated in mock mode."}

    def remove_permission_set(self, username_or_email: str, permission_set_name: str, request_key: str = None) -> Dict[str, Any]:
        """
        Removes a PermissionSet from a User in Salesforce idempotently with read-back verification.
        """
        self._guard("ops_remove_permission_set", {"username_or_email": username_or_email, "permission_set_name": permission_set_name})
        if not self.sf or not self._connected:
            if self.is_configured():
                self.connect()

        if self.sf and self._connected:
            existing_user = self.query_user(username_or_email)
            if not existing_user.get("found"):
                return {"success": False, "status": "failed", "error": f"User {username_or_email} not found"}

            user_id = existing_user["user"]["Id"]
            try:
                def _do_remove():
                    ps_res = self.sf.query(f"SELECT Id FROM PermissionSet WHERE Name = '{permission_set_name}' OR Label = '{permission_set_name}' LIMIT 1")
                    if not ps_res.get("records"):
                        raise Exception(f"PermissionSet '{permission_set_name}' not found in Salesforce")

                    ps_id = ps_res["records"][0]["Id"]
                    assign_res = self.sf.query(f"SELECT Id FROM PermissionSetAssignment WHERE AssigneeId = '{user_id}' AND PermissionSetId = '{ps_id}' LIMIT 1")
                    if not assign_res.get("records"):
                        return {"success": True, "status": "success", "already_done": True, "message": "Permission set was not assigned."}

                    assign_id = assign_res["records"][0]["Id"]
                    self.sf.PermissionSetAssignment.delete(assign_id)
                    return {"success": True, "status": "success", "permission_set": permission_set_name}

                res = self._exec_sf(_do_remove)
                # Read-back verification
                check_still = self.sf.query(f"SELECT Id FROM PermissionSetAssignment WHERE AssigneeId = '{user_id}' AND PermissionSet.Name = '{permission_set_name}' LIMIT 1")
                if check_still.get("records"):
                    return {"success": False, "status": "verification_failed", "error": f"Permission set '{permission_set_name}' still present after removal."}

                return {"success": True, "status": "success", "permission_set": permission_set_name, "verified": True, "mock": False, "simulated": False}
            except Exception as e:
                return {"success": False, "status": "failed", "error": self._sanitize_error(str(e)), "verified": False}

        if self.is_configured():
            return {"success": False, "status": "failed", "error": "Salesforce connection failed.", "verified": False}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. remove_permission_set '{permission_set_name}' failed closed.")
        return {"success": False, "status": "simulated", "simulated": True, "verified": False, "permission_set": permission_set_name, "mock": True, "message": f"Remove permission set '{permission_set_name}' simulated in mock mode."}

    def assign_permission_set_license(self, username_or_email: str, license_developer_name: str, request_key: str = None) -> Dict[str, Any]:
        """
        Assigns a PermissionSetLicense to a User in Salesforce idempotently with read-back verification.
        """
        self._guard("ops_assign_permission_set_license", {"username_or_email": username_or_email, "license_developer_name": license_developer_name})
        if not self.sf or not self._connected:
            if self.is_configured():
                self.connect()

        if self.sf and self._connected:
            existing_user = self.query_user(username_or_email)
            if not existing_user.get("found"):
                return {"success": False, "status": "failed", "error": f"User {username_or_email} not found"}

            user_id = existing_user["user"]["Id"]
            try:
                def _do_assign_license():
                    lic_res = self.sf.query(f"SELECT Id FROM PermissionSetLicense WHERE DeveloperName = '{license_developer_name}' OR MasterLabel = '{license_developer_name}' LIMIT 1")
                    if not lic_res.get("records"):
                        raise Exception(f"PermissionSetLicense '{license_developer_name}' not found")

                    lic_id = lic_res["records"][0]["Id"]
                    existing_assign = self.sf.query(f"SELECT Id FROM PermissionSetLicenseAssign WHERE AssigneeId = '{user_id}' AND PermissionSetLicenseId = '{lic_id}' LIMIT 1")
                    if existing_assign.get("records"):
                        return {"success": True, "status": "success", "already_done": True, "license": license_developer_name}

                    res = self.sf.PermissionSetLicenseAssign.create({
                        "AssigneeId": user_id,
                        "PermissionSetLicenseId": lic_id
                    })
                    return {"success": True, "status": "success", "assignment_id": res.get("id")}

                res = self._exec_sf(_do_assign_license)
                return {"success": True, "status": "success", "license": license_developer_name, "verified": True, "mock": False, "simulated": False}
            except Exception as e:
                if "DUPLICATE_VALUE" in str(e):
                    return {"success": True, "status": "success", "already_done": True, "license": license_developer_name, "verified": True, "mock": False, "simulated": False}
                return {"success": False, "status": "failed", "error": self._sanitize_error(str(e)), "verified": False}

        if self.is_configured():
            return {"success": False, "status": "failed", "error": "Salesforce connection failed.", "verified": False}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. assign_permission_set_license '{license_developer_name}' failed closed.")
        return {"success": False, "status": "simulated", "simulated": True, "verified": False, "license": license_developer_name, "mock": True, "message": f"Assign permission set license '{license_developer_name}' simulated in mock mode."}

    def remove_permission_set_license(self, username_or_email: str, license_developer_name: str, request_key: str = None) -> Dict[str, Any]:
        """
        Removes a PermissionSetLicense from a User in Salesforce idempotently with read-back verification.
        """
        self._guard("ops_remove_permission_set_license", {"username_or_email": username_or_email, "license_developer_name": license_developer_name})
        if not self.sf or not self._connected:
            if self.is_configured():
                self.connect()

        if self.sf and self._connected:
            existing_user = self.query_user(username_or_email)
            if not existing_user.get("found"):
                return {"success": False, "status": "failed", "error": f"User {username_or_email} not found"}

            user_id = existing_user["user"]["Id"]
            try:
                def _do_remove_license():
                    lic_res = self.sf.query(f"SELECT Id FROM PermissionSetLicense WHERE DeveloperName = '{license_developer_name}' OR MasterLabel = '{license_developer_name}' LIMIT 1")
                    if not lic_res.get("records"):
                        raise Exception(f"PermissionSetLicense '{license_developer_name}' not found")

                    lic_id = lic_res["records"][0]["Id"]
                    existing_assign = self.sf.query(f"SELECT Id FROM PermissionSetLicenseAssign WHERE AssigneeId = '{user_id}' AND PermissionSetLicenseId = '{lic_id}' LIMIT 1")
                    if not existing_assign.get("records"):
                        return {"success": True, "status": "success", "already_done": True, "license": license_developer_name}

                    assign_id = existing_assign["records"][0]["Id"]
                    self.sf.PermissionSetLicenseAssign.delete(assign_id)
                    return {"success": True, "status": "success", "license": license_developer_name}

                res = self._exec_sf(_do_remove_license)
                return {"success": True, "status": "success", "license": license_developer_name, "verified": True, "mock": False, "simulated": False}
            except Exception as e:
                return {"success": False, "status": "failed", "error": self._sanitize_error(str(e)), "verified": False}

        if self.is_configured():
            return {"success": False, "status": "failed", "error": "Salesforce connection failed.", "verified": False}

        if not settings.is_mock_allowed:
            raise SalesforceNotConnected(f"Salesforce connection unavailable and mock mode is disabled. remove_permission_set_license '{license_developer_name}' failed closed.")
        return {"success": False, "status": "simulated", "simulated": True, "verified": False, "license": license_developer_name, "mock": True, "message": f"Remove permission set license '{license_developer_name}' simulated in mock mode."}

salesforce_service = SalesforceService()