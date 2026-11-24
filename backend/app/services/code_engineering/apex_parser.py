"""
Salesforce Apex Code Intelligence - Static Parser
Phase 1: Safe, deterministic regex/AST scanner for Apex classes, triggers, SOQL queries,
DML statements, governor limit hazards (queries/DML in loops), and null pointer dereferences.
"""

import re
import logging
from typing import List, Dict, Any, Tuple, Optional
from app.models.apex_intelligence_models import (
    ApexSymbol,
    ApexDependency,
    ApexSourceStructure,
    ApexDiagnosticFinding
)

logger = logging.getLogger(__name__)


def strip_apex_comments(source: str) -> str:
    """
    Strips single-line and multi-line comments from Apex code while preserving
    line count by replacing lines inside multi-line comments with newlines.
    """
    def preserve_newlines(match):
        return "\n" * match.group(0).count("\n")

    # Replace block comments /* ... */
    no_block = re.sub(r"/\*.*?\*/", preserve_newlines, source, flags=re.DOTALL)
    # Replace single line comments // ...
    no_comments = re.sub(r"//[^\r\n]*", "", no_block)
    return no_comments


class ApexParser:
    """
    Deterministic static parser for Apex files (.cls, .trigger).
    Extracts symbols, queries, DML, and detects architectural anti-patterns / runtime hazards.
    """

    # Apex class/interface/enum pattern: permits modifiers in any order
    CLASS_RE = re.compile(
        r"(?i)\b((?:(?:public|private|global|protected|abstract|virtual|with\s+sharing|without\s+sharing|inherited\s+sharing)\s+)*)"
        r"\b(class|interface|enum)\s+([a-zA-Z0-9_]+)"
        r"(?:\s+extends\s+([a-zA-Z0-9_]+))?"
        r"(?:\s+implements\s+([a-zA-Z0-9_,\s]+))?"
    )

    # Apex trigger pattern
    TRIGGER_RE = re.compile(
        r"(?i)\btrigger\s+([a-zA-Z0-9_]+)\s+on\s+([a-zA-Z0-9_]+)\s*\(([^)]+)\)"
    )

    # Method pattern: allows optional visibility (defaults to private in Apex)
    METHOD_RE = re.compile(
        r"(?i)(?:(@(?:isTest|AuraEnabled|InvocableMethod|future|ReadOnly|TestVisible|TestSetup)(?:\([^)]*\))?)\s*)*"
        r"(?:(public|private|global|protected)\s+)?"
        r"(?:(static)\s+)?"
        r"([a-zA-Z0-9_<>,\[\]\s]+)\s+"
        r"([a-zA-Z0-9_]+)\s*\(([^)]*)\)"
    )

    # Annotation pattern
    ANNOTATION_RE = re.compile(
        r"@(?:isTest|AuraEnabled|InvocableMethod|future|ReadOnly|TestVisible|TestSetup)(?:\([^)]*\))?",
        re.IGNORECASE
    )

    # SOQL inline query pattern: [SELECT ... FROM Object]
    SOQL_RE = re.compile(
        r"\[\s*SELECT\s+.*?\s+FROM\s+([a-zA-Z0-9_]+)(?:\s+WHERE\s+.*?)?\]",
        re.IGNORECASE | re.DOTALL
    )

    # Standalone DML operations
    DML_RE = re.compile(
        r"(?i)\b(insert|update|delete|undelete|upsert)\s+([a-zA-Z0-9_]+);"
    )

    # Database DML methods
    DATABASE_DML_RE = re.compile(
        r"(?i)\bDatabase\.(insert|update|delete|undelete|upsert)\s*\(([^)]+)\)"
    )

    # Loop pattern (for governor limit hazard detection)
    LOOP_START_RE = re.compile(
        r"(?i)\b(for|while)\s*\([^)]*\)\s*\{"
    )

    def parse_file(self, file_path: str, content: str) -> ApexSourceStructure:
        """
        Parses an Apex source file safely and deterministically.
        Guaranteed not to raise an unhandled exception: degraded partial structure is returned on failure.
        """
        symbols: List[ApexSymbol] = []
        dependencies: List[ApexDependency] = []
        hazards: List[Dict[str, Any]] = []
        np_hazards: List[Dict[str, Any]] = []
        parsing_status = "complete"

        soql_count = 0
        dml_count = 0
        classes_count = 0
        triggers_count = 0

        try:
            clean_content = strip_apex_comments(content)
            lines = clean_content.splitlines()

            # 1. Parse Classes / Interfaces / Enums
            for match in self.CLASS_RE.finditer(clean_content):
                modifiers_prefix, kind, name, ext_class, impl_ifaces = match.groups()
                line_no = clean_content[:match.start()].count("\n") + 1
                classes_count += 1

                pref_lower = (modifiers_prefix or "").lower()
                if "with sharing" in pref_lower:
                    sharing_str = "with sharing"
                elif "without sharing" in pref_lower:
                    sharing_str = "without sharing"
                elif "inherited sharing" in pref_lower:
                    sharing_str = "inherited sharing"
                else:
                    sharing_str = None

                symbols.append(ApexSymbol(
                    name=name,
                    kind=kind.lower(),
                    file_path=file_path,
                    line_number=line_no,
                    signature=match.group(0).strip()[:150],
                    sharing_model=sharing_str
                ))

                if ext_class:
                    dependencies.append(ApexDependency(
                        source_symbol=name,
                        target_symbol=ext_class.strip(),
                        dependency_type="extends",
                        file_path=file_path,
                        line_number=line_no
                    ))

                if impl_ifaces:
                    for iface in impl_ifaces.split(","):
                        iface_clean = iface.strip()
                        if iface_clean:
                            dependencies.append(ApexDependency(
                                source_symbol=name,
                                target_symbol=iface_clean,
                                dependency_type="implements",
                                file_path=file_path,
                                line_number=line_no
                            ))

            # 2. Parse Triggers
            for match in self.TRIGGER_RE.finditer(clean_content):
                trig_name, sobject_name, events = match.groups()
                line_no = clean_content[:match.start()].count("\n") + 1
                triggers_count += 1

                symbols.append(ApexSymbol(
                    name=trig_name,
                    kind="trigger",
                    file_path=file_path,
                    line_number=line_no,
                    signature=match.group(0).strip()[:150],
                    target_sobject=sobject_name
                ))

                dependencies.append(ApexDependency(
                    source_symbol=trig_name,
                    target_symbol=sobject_name,
                    dependency_type="dml_target",
                    file_path=file_path,
                    line_number=line_no
                ))

            # 3. Parse Methods (including annotations on preceding lines)
            pending_annotations = []
            for line_idx, line in enumerate(lines, start=1):
                stripped_line = line.strip()
                if not stripped_line:
                    continue

                ann_matches = self.ANNOTATION_RE.findall(stripped_line)
                if ann_matches and not re.search(r"\b(class|interface|enum)\b", stripped_line, re.IGNORECASE):
                    if not re.search(r"\b(?:void|String|Integer|Boolean|Id|List|Set|Map|[a-zA-Z0-9_]+)\s+[a-zA-Z0-9_]+\s*\(", stripped_line):
                        pending_annotations.extend(ann_matches)
                        continue

                m_match = self.METHOD_RE.search(stripped_line)
                if m_match:
                    ann, vis, is_stat, ret_type, m_name, params = m_match.groups()
                    if m_name.lower() not in ["if", "for", "while", "switch", "catch"]:
                        annotations_list = list(pending_annotations)
                        if ann and ann.strip() not in annotations_list:
                            annotations_list.append(ann.strip())
                        on_line_anns = self.ANNOTATION_RE.findall(stripped_line)
                        for a in on_line_anns:
                            if a not in annotations_list:
                                annotations_list.append(a)

                        symbols.append(ApexSymbol(
                            name=m_name,
                            kind="method",
                            file_path=file_path,
                            line_number=line_idx,
                            signature=stripped_line[:150],
                            annotations=annotations_list
                        ))
                        pending_annotations = []
                else:
                    if stripped_line and not ann_matches:
                        pending_annotations = []

            # 4. Parse SOQL Queries
            for match in self.SOQL_RE.finditer(clean_content):
                soql_count += 1
                target_obj = match.group(1).strip()
                line_no = clean_content[:match.start()].count("\n") + 1
                dependencies.append(ApexDependency(
                    source_symbol=file_path.split("/")[-1].replace(".cls", "").replace(".trigger", ""),
                    target_symbol=target_obj,
                    dependency_type="soql_from",
                    file_path=file_path,
                    line_number=line_no
                ))

            # 5. Parse DML
            for match in self.DML_RE.finditer(clean_content):
                dml_count += 1
            for match in self.DATABASE_DML_RE.finditer(clean_content):
                dml_count += 1

            # 6. Detect Anti-Patterns / Governor Limit Hazards
            loop_hazards = self._detect_loop_hazards(clean_content, file_path, symbols)
            hazards.extend(loop_hazards)

            # 7. Detect Null Pointer Hazards
            np_findings = self._detect_null_pointer_hazards(clean_content, file_path)
            np_hazards.extend(np_findings)

        except Exception as e:
            logger.warning(f"[ApexParser] Error parsing {file_path}: {e}")
            parsing_status = "partial"

        return ApexSourceStructure(
            parsing_status=parsing_status,
            symbols=symbols,
            dependencies=dependencies,
            classes_count=classes_count,
            triggers_count=triggers_count,
            soql_queries_count=soql_count,
            dml_operations_count=dml_count,
            governor_limit_hazards=hazards,
            null_pointer_hazards=np_hazards
        )

    def _find_loop_intervals(self, clean_content: str) -> List[Dict[str, Any]]:
        """
        Finds all (start_line, end_line) ranges for for/while loop blocks, handling nested loops.
        """
        intervals = []
        lines = clean_content.splitlines()
        loop_stack = []

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()

            # Check if this line starts one or more loops
            loop_matches = list(re.finditer(r"(?i)\b(for|while)\s*\(", stripped))
            if loop_matches:
                for lm in loop_matches:
                    loop_stack.append({
                        "start_line": idx,
                        "header": stripped[:100],
                        "brace_count": 0,
                        "saw_open_brace": False
                    })

            # Track braces for all currently active loops in the stack
            if loop_stack:
                opens = line.count("{")
                closes = line.count("}")
                for loop in loop_stack:
                    if opens > 0:
                        loop["saw_open_brace"] = True
                    loop["brace_count"] += opens - closes

                # Close loops whose braces reached <= 0 after seeing an open brace
                closed_loops = []
                remaining_loops = []
                for loop in loop_stack:
                    if loop["saw_open_brace"] and loop["brace_count"] <= 0:
                        loop["end_line"] = idx
                        intervals.append(loop)
                    else:
                        remaining_loops.append(loop)
                loop_stack = remaining_loops

        # In case of unclosed loop, close at last line
        for loop in loop_stack:
            loop["end_line"] = len(lines)
            intervals.append(loop)

        return intervals

    def _find_enclosing_method(self, line_no: int, symbols: List[ApexSymbol]) -> Optional[str]:
        """Finds the closest method symbol preceding line_no."""
        method_candidates = [
            s for s in symbols
            if s.kind == "method" and s.line_number is not None and s.line_number <= line_no
        ]
        if method_candidates:
            # Sort by line_number descending to get the closest enclosing method
            method_candidates.sort(key=lambda s: s.line_number, reverse=True)
            return method_candidates[0].name
        return None

    def _detect_loop_hazards(
        self,
        clean_content: str,
        file_path: str,
        symbols: List[ApexSymbol]
    ) -> List[Dict[str, Any]]:
        """
        Scans for SOQL queries or DML operations nested within for/while loops.
        Handles both single-line and multi-line queries across nested loops.
        """
        hazards = []
        lines = clean_content.splitlines()
        loop_intervals = self._find_loop_intervals(clean_content)

        if not loop_intervals:
            return hazards

        # 1. Detect SOQL inside loops (including multi-line SOQL)
        for match in self.SOQL_RE.finditer(clean_content):
            q_start_line = clean_content[:match.start()].count("\n") + 1
            for loop in loop_intervals:
                if loop["start_line"] <= q_start_line <= loop["end_line"]:
                    enc_method = self._find_enclosing_method(q_start_line, symbols)
                    hazards.append({
                        "hazard_type": "SOQL_IN_LOOP",
                        "severity": "CRITICAL",
                        "line_number": q_start_line,
                        "loop_line": loop["start_line"],
                        "enclosing_method": enc_method,
                        "code_snippet": match.group(0).strip()[:150],
                        "rule": "Apex Governor Limit: Never execute SOQL inside loops (LimitException: 101)"
                    })
                    break

        # 2. Detect DML inside loops
        for loop in loop_intervals:
            for l_idx in range(loop["start_line"], min(loop["end_line"] + 1, len(lines) + 1)):
                line_str = lines[l_idx - 1].strip()
                dml_match = self.DML_RE.search(line_str)
                db_dml_match = self.DATABASE_DML_RE.search(line_str)
                if dml_match or db_dml_match:
                    enc_method = self._find_enclosing_method(l_idx, symbols)
                    hazards.append({
                        "hazard_type": "DML_IN_LOOP",
                        "severity": "CRITICAL",
                        "line_number": l_idx,
                        "loop_line": loop["start_line"],
                        "enclosing_method": enc_method,
                        "code_snippet": line_str[:120],
                        "rule": "Apex Governor Limit: Never execute DML statements inside loops (LimitException: 151)"
                    })

        return hazards

    def _detect_null_pointer_hazards(self, clean_content: str, file_path: str) -> List[Dict[str, Any]]:
        """
        Detects un-guarded field or method access patterns that trigger System.NullPointerException,
        e.g., [SELECT ...].get(0) or map.get(key).field without null check.
        """
        hazards = []
        lines = clean_content.splitlines()

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()

            # Pattern 1: direct index dereference on inline query: [SELECT ...][0] or [SELECT ...].get(0)
            if re.search(r"\[\s*SELECT\s+.*?\s+FROM\s+[a-zA-Z0-9_]+.*?\]\s*(\[\s*0\s*\]|\.get\s*\(\s*0\s*\))", stripped, re.IGNORECASE):
                hazards.append({
                    "hazard_type": "UNGUARDED_SOQL_INDEX",
                    "severity": "HIGH",
                    "line_number": idx,
                    "code_snippet": stripped[:120],
                    "rule": "NullPointerException Risk: Direct index access on SOQL result without checking isEmpty()"
                })

            # Pattern 2: chained dereference on map.get(x).field
            elif re.search(r"\b[a-zA-Z0-9_]+\.get\s*\([^)]+\)\s*\.[a-zA-Z0-9_]+", stripped):
                # Ignore if guarded on the same line or uses safe navigation
                if "if (" not in stripped and "?." not in stripped and "!= null" not in stripped:
                    hazards.append({
                        "hazard_type": "UNCHECKED_MAP_GET_DEREFERENCE",
                        "severity": "MEDIUM",
                        "line_number": idx,
                        "code_snippet": stripped[:120],
                        "rule": "NullPointerException Risk: Map.get() value dereferenced without null check or safe navigation operator (?.)",
                        "limitation_note": "Static observation: Chained Map.get() dereference. If guarded in preceding lines, this is a non-defect."
                    })

            # Pattern 3: unguarded list index dereference: var[0] or var.get(0)
            elif re.search(r"\b([a-zA-Z0-9_]+)\s*(\[\s*0\s*\]|\.get\s*\(\s*0\s*\))", stripped):
                # Check if preceded or guarded by isEmpty() or size()
                preceding_context = " ".join(lines[max(0, idx - 4):idx])
                is_guarded = "isEmpty()" in preceding_context or ".size()" in preceding_context or "if (" in stripped
                if not is_guarded and not stripped.startswith("//"):
                    hazards.append({
                        "hazard_type": "UNCHECKED_LIST_INDEX",
                        "severity": "MEDIUM",
                        "line_number": idx,
                        "code_snippet": stripped[:120],
                        "rule": "NullPointerException Risk: List index access without explicit isEmpty() check",
                        "limitation_note": "Static observation: List indexed without inline isEmpty() check. If verified in surrounding control flow, this is safe."
                    })

        return hazards


apex_parser = ApexParser()
