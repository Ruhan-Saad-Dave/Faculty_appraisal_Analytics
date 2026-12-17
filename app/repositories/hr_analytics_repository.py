import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.schema_reflector import SchemaReflector
from app.utils.entity_resolution import format_department_label, normalize_designation

TEACHING_ROLES = {"faculty", "hod", "director", "dean", "center_head"}
NON_TEACHING_ROLES = {"non_teaching_staff", "staff", "reporting_officer", "registrar"}
FINALIZED_STATUSES = {"reviewed", "vc approved", "vc reviewed", "completed"}


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _parse_json(val: Any) -> Any:
    if isinstance(val, (dict, list)):
        return val
    if isinstance(val, str):
        s = val.strip()
        if s.startswith("{") or s.startswith("["):
            try:
                return json.loads(s)
            except Exception:
                return None
    return None


def _parse_dt(val: Any) -> Optional[datetime]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str):
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return None
    return None


def _days_since(dt: Optional[datetime]) -> int:
    if not dt:
        return 0
    now = datetime.now(timezone.utc)
    delta = now - dt
    return max(0, delta.days)


def _performance_band(pct: Optional[float], status: str) -> str:
    st = (status or "").strip().lower()
    if not st or st in ("pending", "draft", "not submitted"):
        return "Pending"
    if pct is None or pct <= 0:
        return "Pending"
    if pct >= 85.0:
        return "Outstanding"
    if pct >= 70.0:
        return "Exceeds Expectations"
    if pct >= 55.0:
        return "Meets Expectations"
    return "Needs Improvement"


class HrAnalyticsRepository:
    """
    Unified HR & Executive Appraisal Analytics repository supporting:
    - Built-in Standard & Creative appraisals
    - Dynamic Form Builder (`form_section_definitions` + `custom_section_rows` + `appraisal_snapshots`)
    - Non-Teaching Staff (`non_teaching_appraisals` + `nt_workflow_instances`)
    - Multi-tier Reviewer Scoreboards, Variance Flags, Performance Bands, YoY Progression, and SLA Bottlenecks
    Works cleanly on BOTH PostgreSQL and SQLite.
    """

    def __init__(self, db: Session):
        self.db = db
        self.reflector = SchemaReflector(db)

    def _table(self, *candidates: str) -> Optional[str]:
        return self.reflector.resolve_table_name(list(candidates))

    def _rows(self, table_name: Optional[str]) -> List[Dict[str, Any]]:
        if not table_name:
            return []
        return [dict(r) for r in self.db.execute(text(f'SELECT * FROM "{table_name}"')).mappings().all()]

    def get_executive_report(self, filters: Dict[str, Any]) -> Dict[str, Any]:
        t_users = self._table("faculty_profiles", "users")
        t_schools = self._table("schools")
        t_configs = self._table("appraisal_config", "appraisal_configs")
        t_decls = self._table("declarations")
        t_revs = self._table("appraisal_reviews")
        t_snaps = self._table("appraisal_snapshots")
        t_fsd = self._table("form_section_definitions")
        t_csr = self._table("custom_section_rows")
        t_nt = self._table("non_teaching_appraisals")

        users_raw = self._rows(t_users)
        schools_raw = self._rows(t_schools)
        configs_raw = self._rows(t_configs)
        decls_raw = self._rows(t_decls)
        revs_raw = self._rows(t_revs)
        snaps_raw = self._rows(t_snaps)
        fsd_raw = self._rows(t_fsd)
        csr_raw = self._rows(t_csr)
        nt_raw = self._rows(t_nt)

        # 1. Resolve available academic years & selected year / previous year
        year_set = set()
        open_year = None
        for c in configs_raw:
            yr = c.get("academic_year")
            if yr:
                year_set.add(str(yr))
                if c.get("is_open"):
                    open_year = str(yr)
        for d in decls_raw:
            if d.get("academic_year"):
                year_set.add(str(d["academic_year"]))
        for n in nt_raw:
            if n.get("academic_year"):
                year_set.add(str(n["academic_year"]))

        available_years = sorted(year_set, reverse=True)
        requested_year = (filters.get("academic_year") or "").strip()
        if requested_year and requested_year.lower() != "all" and requested_year in year_set:
            selected_year = requested_year
        elif open_year:
            selected_year = open_year
        elif available_years:
            selected_year = available_years[0]
        else:
            selected_year = ""

        # Identify previous year for Year-over-Year (YoY) comparison
        prev_year = None
        if selected_year in available_years:
            idx = available_years.index(selected_year)
            if idx + 1 < len(available_years):
                prev_year = available_years[idx + 1]

        # 2. Index Schools & Dynamic Form Section Definitions
        schools_by_code: Dict[str, Dict[str, Any]] = {}
        for s in schools_raw:
            code = str(s.get("code") or "").strip()
            if code:
                schools_by_code[code.lower()] = s

        fsd_by_family: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        family_labels: Dict[str, str] = {}
        for sec in fsd_raw:
            if sec.get("active") is False:
                continue
            fam = str(sec.get("form_family") or "").strip()
            if not fam:
                continue
            fsd_by_family[fam].append(sec)
            if sec.get("family_label") and fam not in family_labels:
                family_labels[fam] = str(sec["family_label"])

        # Index snapshots, declarations, reviews, custom rows by (email, year)
        decl_map: Dict[tuple[str, str], Dict[str, Any]] = {}
        for d in decls_raw:
            em = str(d.get("faculty_email") or "").strip().lower()
            yr = str(d.get("academic_year") or "").strip()
            if em and yr:
                decl_map[(em, yr)] = d

        snap_map: Dict[tuple[str, str], Dict[str, Any]] = {}
        for sn in snaps_raw:
            em = str(sn.get("faculty_email") or "").strip().lower()
            yr = str(sn.get("academic_year") or "").strip()
            if em and yr:
                snap_map[(em, yr)] = _parse_json(sn.get("payload")) or {}

        rev_map: Dict[tuple[str, str], Dict[str, Dict[str, Any]]] = defaultdict(dict)
        for rv in revs_raw:
            em = str(rv.get("faculty_email") or "").strip().lower()
            yr = str(rv.get("academic_year") or "").strip()
            role = str(rv.get("reviewer_role") or "").strip().lower()
            if em and yr and role:
                rev_map[(em, yr)][role] = rv

        csr_map: Dict[tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
        for cr in csr_raw:
            em = str(cr.get("faculty_email") or "").strip().lower()
            yr = str(cr.get("academic_year") or "").strip()
            if em and yr:
                csr_map[(em, yr)].append(cr)

        nt_map: Dict[tuple[str, str], Dict[str, Any]] = {}
        for n in nt_raw:
            em = str(n.get("staff_email") or "").strip().lower()
            yr = str(n.get("academic_year") or "").strip()
            if em and yr:
                nt_map[(em, yr)] = n

        # Filter criteria & dynamic confidentiality scope
        f_school = (filters.get("school") or "").strip().lower()
        f_dept = (filters.get("department") or "").strip().lower()
        f_form = (filters.get("form_family") or "").strip().lower()
        f_band = (filters.get("band") or "").strip().lower()
        f_search = (filters.get("search") or "").strip().lower()

        access_scope = str(filters.get("scope") or "all").strip().lower()
        access_scope_label = str(filters.get("scope_label") or "All University")
        raw_allowed_schools = filters.get("allowed_schools")
        allowed_schools_lower = (
            {str(s).strip().lower() for s in raw_allowed_schools if s}
            if raw_allowed_schools is not None
            else None
        )
        forced_department = (filters.get("forced_department") or "").strip().lower()

        def _compute_faculty_final_score(email: str, yr: str) -> Optional[float]:
            revs = rev_map.get((email, yr), {})
            for r_role in ("vc", "dean", "director", "center_head", "hod"):
                if r_role in revs and revs[r_role].get("total_score") is not None:
                    sc = _safe_float(revs[r_role].get("total_score"))
                    if sc > 0:
                        return round(sc, 2)
            decl = decl_map.get((email, yr))
            if decl and decl.get("grand_total") is not None:
                sc = _safe_float(decl.get("grand_total"))
                if sc > 0:
                    return round(sc, 2)
            return None

        # 3. Build Teaching Master Scoreboard & Non-Teaching Scoreboard
        teaching_rows: List[Dict[str, Any]] = []
        non_teaching_rows: List[Dict[str, Any]] = []
        non_submitters: List[Dict[str, Any]] = []
        bottleneck_groups: Dict[tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
        school_rollup: Dict[str, Dict[str, Any]] = {}
        form_rollup: Dict[str, Dict[str, Any]] = {}
        band_counts = {
            "Outstanding": 0,
            "Exceeds Expectations": 0,
            "Meets Expectations": 0,
            "Needs Improvement": 0,
            "Pending": 0,
        }

        all_schools_opts = sorted({
            str(u.get("school") or "").strip()
            for u in users_raw
            if u.get("school")
            and str(u.get("school")).lower() not in ("administration", "engineering", "non_engineering")
            and (allowed_schools_lower is None or str(u.get("school")).strip().lower() in allowed_schools_lower)
        })
        all_depts_opts = sorted({
            str(u.get("department") or "").strip()
            for u in users_raw
            if u.get("department")
            and (allowed_schools_lower is None or str(u.get("school") or "").strip().lower() in allowed_schools_lower)
            and (not forced_department or str(u.get("department")).strip().lower() == forced_department)
        })

        for u in users_raw:
            if u.get("is_active") is False:
                continue
            email = str(u.get("email") or "").strip().lower()
            if not email:
                continue
            role = str(u.get("appraisal_role") or "").strip().lower()
            full_name = str(u.get("full_name") or email)
            emp_id = str(u.get("employee_id") or "")
            school = str(u.get("school") or "")
            dept = str(u.get("department") or "")
            desig = str(u.get("designation") or "")

            # Skip pure admin/vc/hr accounts from appraisee scoreboards
            if role in ("admin", "super_admin", "hr", "vc"):
                continue

            # Enforce dynamic Analytics confidentiality scope (division / school / department)
            if access_scope != "all":
                if role in NON_TEACHING_ROLES:
                    continue
                if allowed_schools_lower is not None and school.strip().lower() not in allowed_schools_lower:
                    continue
                if forced_department and dept.strip().lower() != forced_department:
                    continue

            # Apply common school/dept/search filters
            if f_school and f_school != "all" and school.lower() != f_school:
                continue
            if f_dept and f_dept != "all" and dept.lower() != f_dept:
                continue
            if f_search and f_search not in f"{full_name} {email} {emp_id} {school} {dept} {desig}".lower():
                continue

            # ── NON-TEACHING STAFF ──
            if role in NON_TEACHING_ROLES:
                nt_cur = nt_map.get((email, selected_year))
                nt_prev = nt_map.get((email, prev_year)) if prev_year else None
                nt_status = str(nt_cur.get("status") or "Not Submitted") if nt_cur else "Not Submitted"
                self_t = _safe_float(nt_cur.get("self_total")) if nt_cur else 0.0
                ro_t = _safe_float(nt_cur.get("ro_total")) if nt_cur else 0.0
                reg_t = _safe_float(nt_cur.get("registrar_total")) if nt_cur else 0.0
                vc_t = _safe_float(nt_cur.get("vc_total")) if nt_cur else 0.0
                final_nt = vc_t or reg_t or ro_t or self_t
                prev_nt = None
                if nt_prev:
                    prev_nt = _safe_float(nt_prev.get("vc_total")) or _safe_float(nt_prev.get("registrar_total")) or _safe_float(nt_prev.get("self_total")) or None
                yoy_nt = round(final_nt - prev_nt, 2) if (prev_nt is not None and final_nt > 0) else None
                sub_dt = _parse_dt(nt_cur.get("submitted_at")) if nt_cur else None
                wait_days = _days_since(sub_dt) if (nt_cur and nt_status.lower() not in FINALIZED_STATUSES and nt_status.lower() != "draft") else 0

                nt_row = {
                    "email": email,
                    "full_name": full_name,
                    "employee_id": emp_id,
                    "role": role,
                    "designation": desig,
                    "department": dept or "Administration",
                    "status": nt_status,
                    "self_total": round(self_t, 2),
                    "ro_total": round(ro_t, 2),
                    "registrar_total": round(reg_t, 2),
                    "vc_total": round(vc_t, 2),
                    "final_score": round(final_nt, 2),
                    "prev_year_score": round(prev_nt, 2) if prev_nt is not None else None,
                    "yoy_delta": yoy_nt,
                    "submitted_at": sub_dt.isoformat() if sub_dt else None,
                    "days_pending": wait_days,
                }
                non_teaching_rows.append(nt_row)

                if nt_status.lower() in ("not submitted", "draft"):
                    non_submitters.append({
                        "email": email, "full_name": full_name, "school": "Non-Teaching",
                        "department": dept or "Administration", "role": role,
                        "status": nt_status, "form_label": "Non-Teaching Appraisal",
                    })
                elif nt_status.lower() not in FINALIZED_STATUSES:
                    bottleneck_groups[(nt_status, "Non-Teaching")].append({
                        "email": email, "full_name": full_name, "days_waiting": wait_days, "staff_type": "Non-Teaching",
                    })
                continue

            # ── TEACHING FACULTY / HOD / DIRECTOR / DEAN / CENTER HEAD ──
            if role != "faculty":
                # Leadership accounts (hod/director/dean/center_head) are included in scoreboard ONLY if they have a declaration/snapshot for this year
                if (email, selected_year) not in decl_map and (email, selected_year) not in snap_map:
                    continue

            sch_obj = schools_by_code.get(school.lower())
            decl = decl_map.get((email, selected_year))
            snap = snap_map.get((email, selected_year), {})
            snap_form = snap.get("form") if isinstance(snap.get("form"), dict) else {}
            snap_totals = snap.get("totals") if isinstance(snap.get("totals"), dict) else {}
            revs = rev_map.get((email, selected_year), {})
            crows = csr_map.get((email, selected_year), [])

            # Resolve effective form family (respects legacy 2025-2026 preservation!)
            snap_fam = snap.get("form_family") or snap_form.get("form_family") or snap_totals.get("form_family")
            if snap_fam:
                form_family = str(snap_fam).strip()
            elif selected_year == "2025-2026":
                form_family = "creative" if (sch_obj and sch_obj.get("default_form") == "creative") else "standard"
            elif sch_obj and sch_obj.get("default_form"):
                form_family = str(sch_obj["default_form"]).strip()
            else:
                form_family = "standard"

            dyn_secs = [s for s in fsd_by_family.get(form_family, []) if not s.get("storage_table")]
            is_dynamic = bool(form_family not in ("standard", "creative") and (form_family.startswith("custom_") or dyn_secs))
            form_label = (
                family_labels.get(form_family)
                or (sch_obj.get("form_label") if (sch_obj and sch_obj.get("default_form") == form_family and sch_obj.get("form_label")) else None)
                or ("Creative Appraisal" if form_family == "creative" else ("Standard Appraisal" if form_family == "standard" else form_family))
            )

            if f_form and f_form != "all" and form_family.lower() != f_form:
                continue

            # Dynamic parts & true max score
            dynamic_parts: List[Dict[str, Any]] = []
            if is_dynamic:
                if isinstance(snap_totals.get("partTotals"), list) and snap_totals["partTotals"]:
                    dynamic_parts = snap_totals["partTotals"]
                elif dyn_secs:
                    p_agg: Dict[str, Dict[str, Any]] = {}
                    sec_part_map = {str(s.get("code")): str(s.get("part") or "Part A") for s in dyn_secs}
                    for s in dyn_secs:
                        pname = str(s.get("part") or "Part A")
                        if pname not in p_agg:
                            p_agg[pname] = {"part": pname, "score": 0.0, "max": 0.0, "registrar_part": bool(s.get("registrar_part"))}
                        p_agg[pname]["max"] += _safe_float(s.get("max_marks"))
                    for cr in crows:
                        pname = sec_part_map.get(str(cr.get("section_code")), "Custom")
                        if pname in p_agg:
                            p_agg[pname]["score"] = round(p_agg[pname]["score"] + _safe_float(cr.get("score")), 2)
                    dynamic_parts = list(p_agg.values())

                self_max = (
                    _safe_float(snap_totals.get("effectiveGrandMax"))
                    or _safe_float(snap_totals.get("grandMax"))
                    or sum(_safe_float(p.get("max")) for p in dynamic_parts)
                    or 100.0
                )
            else:
                snap_eff_max = _safe_float(snap_totals.get("effectiveGrandMax")) or _safe_float(snap_totals.get("grandMax"))
                if snap_eff_max > 0:
                    self_max = snap_eff_max
                elif form_family == "creative":
                    self_max = 500.0
                elif selected_year == "2025-2026":
                    self_max = 550.0
                else:
                    self_max = 675.0

            status = str(decl.get("status")) if decl and decl.get("status") else ("Draft" if snap else "Not Submitted")
            part_d_status = str(decl.get("part_d_status") or "pending") if decl else "pending"

            self_score = _safe_float(decl.get("grand_total")) if decl else _safe_float(snap_totals.get("grandTotal"))
            if self_score > self_max and not is_dynamic:
                self_max = max(self_max, self_score)

            hod_score = _safe_float(revs["hod"].get("total_score")) if "hod" in revs else None
            ctr_score = _safe_float(revs["center_head"].get("total_score")) if "center_head" in revs else None
            dir_score = _safe_float(revs["director"].get("total_score")) if "director" in revs else None
            dean_score = _safe_float(revs["dean"].get("total_score")) if "dean" in revs else None
            reg_score = _safe_float(revs["registrar"].get("part_d_score") or revs["registrar"].get("total_score")) if "registrar" in revs else None
            vc_score = _safe_float(revs["vc"].get("total_score")) if "vc" in revs else None

            latest_rev = next((v for v in (vc_score, dean_score, dir_score, ctr_score, hod_score) if v is not None and v > 0), None)
            final_score = latest_rev if latest_rev is not None else self_score
            self_pct = round(min(100.0, (self_score / self_max) * 100.0), 1) if (self_max > 0 and self_score > 0) else 0.0
            final_pct = round(min(100.0, (final_score / self_max) * 100.0), 1) if (self_max > 0 and final_score > 0) else 0.0

            variance = round(self_score - latest_rev, 2) if (latest_rev is not None and self_score > 0) else None
            variance_flag = bool(variance is not None and abs(self_pct - final_pct) >= 15.0)

            band = _performance_band(final_pct, status)
            if f_band and f_band != "all" and band.lower() != f_band:
                continue

            prev_score = _compute_faculty_final_score(email, prev_year) if prev_year else None
            yoy_delta = round(final_score - prev_score, 2) if (prev_score is not None and final_score > 0) else None

            sub_dt = _parse_dt(decl.get("submitted_at")) if decl else None
            wait_days = _days_since(sub_dt) if (decl and status.lower() not in FINALIZED_STATUSES and status.lower() != "draft") else 0

            row = {
                "email": email,
                "full_name": full_name,
                "employee_id": emp_id,
                "school": school or "Unassigned",
                "department": format_department_label(dept, school),
                "designation": normalize_designation(desig),
                "role": role,
                "form_family": form_family,
                "form_label": form_label,
                "is_dynamic_form": is_dynamic,
                "dynamic_parts": dynamic_parts,
                "status": status,
                "part_d_status": part_d_status,
                "self_score": round(self_score, 2),
                "self_max": round(self_max, 1),
                "self_pct": self_pct,
                "hod_score": round(hod_score, 2) if hod_score is not None else None,
                "center_head_score": round(ctr_score, 2) if ctr_score is not None else None,
                "director_score": round(dir_score, 2) if dir_score is not None else None,
                "dean_score": round(dean_score, 2) if dean_score is not None else None,
                "registrar_score": round(reg_score, 2) if reg_score is not None else None,
                "vc_score": round(vc_score, 2) if vc_score is not None else None,
                "final_score": round(final_score, 2),
                "final_pct": final_pct,
                "variance": variance,
                "variance_flag": variance_flag,
                "band": band,
                "prev_year_score": prev_score,
                "yoy_delta": yoy_delta,
                "submitted_at": sub_dt.isoformat() if sub_dt else None,
                "days_pending": wait_days,
            }
            teaching_rows.append(row)
            band_counts[band] = band_counts.get(band, 0) + 1

            # School rollup
            sc_key = school or "Unassigned"
            if sc_key not in school_rollup:
                school_rollup[sc_key] = {
                    "school": sc_key,
                    "form_label": form_label,
                    "is_dynamic_form": is_dynamic,
                    "total_faculty": 0,
                    "submitted": 0,
                    "finalized": 0,
                    "_self_sum": 0.0, "_self_n": 0,
                    "_final_sum": 0.0, "_final_n": 0,
                    "_pct_sum": 0.0, "_pct_n": 0,
                }
            sr = school_rollup[sc_key]
            sr["total_faculty"] += 1
            if decl:
                sr["submitted"] += 1
                if status.lower() in FINALIZED_STATUSES:
                    sr["finalized"] += 1
                if self_score > 0:
                    sr["_self_sum"] += self_score
                    sr["_self_n"] += 1
                if final_score > 0:
                    sr["_final_sum"] += final_score
                    sr["_final_n"] += 1
                if final_pct > 0:
                    sr["_pct_sum"] += final_pct
                    sr["_pct_n"] += 1

            # Form family rollup
            if form_family not in form_rollup:
                form_rollup[form_family] = {
                    "form_family": form_family,
                    "label": form_label,
                    "is_custom": is_dynamic,
                    "schools": set(),
                    "total_faculty": 0,
                    "submitted": 0,
                    "finalized": 0,
                    "_score_sum": 0.0, "_score_n": 0,
                    "_pct_sum": 0.0, "_pct_n": 0,
                }
            fr = form_rollup[form_family]
            if school:
                fr["schools"].add(school)
            fr["total_faculty"] += 1
            if decl:
                fr["submitted"] += 1
                if status.lower() in FINALIZED_STATUSES:
                    fr["finalized"] += 1
                if final_score > 0:
                    fr["_score_sum"] += final_score
                    fr["_score_n"] += 1
                if final_pct > 0:
                    fr["_pct_sum"] += final_pct
                    fr["_pct_n"] += 1

            # Non-submitters & reviewer bottlenecks
            if not decl:
                non_submitters.append({
                    "email": email, "full_name": full_name, "school": sc_key,
                    "department": dept or "—", "role": role,
                    "status": status, "form_label": form_label,
                })
            elif status.lower() not in FINALIZED_STATUSES:
                bottleneck_groups[(status, sc_key)].append({
                    "email": email, "full_name": full_name, "days_waiting": wait_days, "staff_type": "Teaching",
                })

        # Finalize school & form rollups
        schools_summary = []
        for sr in school_rollup.values():
            sn = sr.pop("_self_n"); ss = sr.pop("_self_sum")
            fn = sr.pop("_final_n"); fs = sr.pop("_final_sum")
            pn = sr.pop("_pct_n"); ps = sr.pop("_pct_sum")
            sr["completion_rate"] = round((sr["submitted"] / sr["total_faculty"]) * 100.0, 1) if sr["total_faculty"] else 0.0
            sr["avg_self_score"] = round(ss / sn, 1) if sn else 0.0
            sr["avg_final_score"] = round(fs / fn, 1) if fn else 0.0
            sr["avg_final_pct"] = round(ps / pn, 1) if pn else 0.0
            schools_summary.append(sr)
        schools_summary.sort(key=lambda x: (-x["completion_rate"], x["school"]))

        forms_summary = []
        for fr in form_rollup.values():
            sn = fr.pop("_score_n"); ss = fr.pop("_score_sum")
            pn = fr.pop("_pct_n"); ps = fr.pop("_pct_sum")
            fr["schools"] = sorted(fr["schools"])
            fr["avg_score"] = round(ss / sn, 1) if sn else 0.0
            fr["avg_pct"] = round(ps / pn, 1) if pn else 0.0
            forms_summary.append(fr)
        forms_summary.sort(key=lambda x: (0 if x["is_custom"] else 1, -x["submitted"], x["label"]))

        bottlenecks = []
        for (stage, sch), people in bottleneck_groups.items():
            waits = [p["days_waiting"] for p in people]
            oldest = max(people, key=lambda p: p["days_waiting"])
            bottlenecks.append({
                "stage": stage,
                "school": sch,
                "pending_count": len(people),
                "avg_days_waiting": round(sum(waits) / len(waits), 1) if waits else 0.0,
                "max_days_waiting": max(waits) if waits else 0,
                "oldest_member": oldest["full_name"],
                "members": people,
            })
        bottlenecks.sort(key=lambda b: (-b["pending_count"], -b["max_days_waiting"]))

        teaching_rows.sort(key=lambda r: (-r["final_pct"], -r["final_score"], r["full_name"]))
        non_teaching_rows.sort(key=lambda r: (-r["final_score"], r["full_name"]))

        t_submitted = sum(1 for r in teaching_rows if r["status"].lower() not in ("not submitted", "draft"))
        t_finalized = sum(1 for r in teaching_rows if r["status"].lower() in FINALIZED_STATUSES)
        t_pcts = [r["final_pct"] for r in teaching_rows if r["final_pct"] > 0]
        nt_submitted = sum(1 for r in non_teaching_rows if r["status"].lower() not in ("not submitted", "draft"))
        nt_finalized = sum(1 for r in non_teaching_rows if r["status"].lower() in FINALIZED_STATUSES)

        kpis = {
            "total_teaching": len(teaching_rows),
            "teaching_submitted": t_submitted,
            "teaching_finalized": t_finalized,
            "teaching_completion_pct": round((t_submitted / len(teaching_rows)) * 100.0, 1) if teaching_rows else 0.0,
            "avg_teaching_pct": round(sum(t_pcts) / len(t_pcts), 1) if t_pcts else 0.0,
            "dynamic_form_count": sum(1 for r in teaching_rows if r["is_dynamic_form"]),
            "dynamic_form_submitted": sum(1 for r in teaching_rows if r["is_dynamic_form"] and r["status"].lower() not in ("not submitted", "draft")),
            "variance_alerts": sum(1 for r in teaching_rows if r["variance_flag"]),
            "total_non_teaching": len(non_teaching_rows),
            "non_teaching_submitted": nt_submitted,
            "non_teaching_finalized": nt_finalized,
            "total_bottlenecks": sum(b["pending_count"] for b in bottlenecks),
            "total_non_submitters": len(non_submitters),
        }

        yoy_pairs = [
            (r["final_score"], r["prev_year_score"], r["yoy_delta"])
            for r in teaching_rows
            if r["yoy_delta"] is not None and r["prev_year_score"] is not None
        ]
        yoy_comparison = {
            "current_year": selected_year,
            "previous_year": prev_year,
            "comparable_count": len(yoy_pairs),
            "improved_count": sum(1 for _, _, d in yoy_pairs if d > 0.5),
            "declined_count": sum(1 for _, _, d in yoy_pairs if d < -0.5),
            "steady_count": sum(1 for _, _, d in yoy_pairs if -0.5 <= d <= 0.5),
            "avg_current_score": round(sum(c for c, _, _ in yoy_pairs) / len(yoy_pairs), 1) if yoy_pairs else 0.0,
            "avg_previous_score": round(sum(p for _, p, _ in yoy_pairs) / len(yoy_pairs), 1) if yoy_pairs else 0.0,
            "avg_delta": round(sum(d for _, _, d in yoy_pairs) / len(yoy_pairs), 1) if yoy_pairs else 0.0,
        }

        return {
            "academic_year": selected_year,
            "previous_year": prev_year,
            "available_years": available_years,
            "access_scope": {
                "scope": access_scope,
                "scope_label": access_scope_label,
                "allowed_schools": raw_allowed_schools,
                "forced_department": filters.get("forced_department"),
            },
            "filter_options": {
                "schools": all_schools_opts,
                "departments": all_depts_opts,
                "form_families": [{"value": f["form_family"], "label": f["label"], "is_custom": f["is_custom"]} for f in forms_summary],
                "bands": list(band_counts.keys()),
            },
            "kpis": kpis,
            "yoy_comparison": yoy_comparison,
            "band_distribution": band_counts,
            "schools_summary": schools_summary,
            "forms_summary": forms_summary,
            "teaching_scoreboard": teaching_rows,
            "non_teaching_scoreboard": non_teaching_rows,
            "bottlenecks": bottlenecks,
            "non_submitters": non_submitters,
        }

    def get_employee_dossier(self, email: str, academic_year: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Detailed single-employee HR dossier (Teaching built-in/dynamic or Non-Teaching)."""
        target = (email or "").strip().lower()
        if not target:
            return None

        t_users = self._table("faculty_profiles", "users")
        t_schools = self._table("schools")
        t_decls = self._table("declarations")
        t_revs = self._table("appraisal_reviews")
        t_snaps = self._table("appraisal_snapshots")
        t_fsd = self._table("form_section_definitions")
        t_csr = self._table("custom_section_rows")
        t_docs = self._table("appraisal_documents")
        t_nt = self._table("non_teaching_appraisals")

        user = next(
            (u for u in self._rows(t_users) if str(u.get("email") or "").strip().lower() == target),
            None,
        )
        if not user:
            return None

        role = str(user.get("appraisal_role") or "").strip().lower()
        school = str(user.get("school") or "")
        is_nt = role in NON_TEACHING_ROLES

        # Load matching records for this employee
        decls = [
            d for d in self._rows(t_decls)
            if str(d.get("faculty_email") or "").strip().lower() == target
        ]
        revs = [
            r for r in self._rows(t_revs)
            if str(r.get("faculty_email") or "").strip().lower() == target
        ]
        snaps = [
            s for s in self._rows(t_snaps)
            if str(s.get("faculty_email") or "").strip().lower() == target
        ]
        csrs = [
            c for c in self._rows(t_csr)
            if str(c.get("faculty_email") or "").strip().lower() == target
        ]
        docs = [
            d for d in self._rows(t_docs)
            if str(d.get("faculty_email") or d.get("uploaded_by") or "").strip().lower() == target
        ]
        nts = [
            n for n in self._rows(t_nt)
            if str(n.get("staff_email") or n.get("email") or "").strip().lower() == target
        ]

        # Determine available years & selected year
        yr_set = set()
        for coll in (decls, snaps, nts):
            for item in coll:
                if item.get("academic_year"):
                    yr_set.add(str(item["academic_year"]))
        available_years = sorted(yr_set, reverse=True)
        selected_year = (
            academic_year
            if (academic_year and (academic_year in yr_set or not yr_set))
            else (available_years[0] if available_years else "2026-2027")
        )

        profile = {
            "email": target,
            "full_name": str(user.get("full_name") or target),
            "employee_id": str(user.get("employee_id") or ""),
            "school": school or ("Non-Teaching" if is_nt else "Unassigned"),
            "department": str(user.get("department") or "—"),
            "designation": str(user.get("designation") or role.title()),
            "role": role,
            "staff_type": "Non-Teaching" if is_nt else "Teaching",
        }

        if is_nt:
            nt_cur = next((n for n in nts if str(n.get("academic_year")) == selected_year), None)
            history = []
            for n in sorted(nts, key=lambda x: str(x.get("academic_year") or ""), reverse=True):
                final_s = (
                    _safe_float(n.get("vc_total"))
                    or _safe_float(n.get("registrar_total"))
                    or _safe_float(n.get("ro_total"))
                    or _safe_float(n.get("self_total"))
                )
                history.append({
                    "academic_year": str(n.get("academic_year") or ""),
                    "status": str(n.get("status") or "Draft"),
                    "self_score": round(_safe_float(n.get("self_total")), 2),
                    "final_score": round(final_s, 2),
                    "form_label": "Non-Teaching Appraisal",
                })
            reviews_list = []
            if nt_cur:
                for tier, sc_key, rem_key in (
                    ("Reporting Officer", "ro_total", "ro_remarks"),
                    ("Registrar", "registrar_total", "registrar_remarks"),
                    ("Vice Chancellor", "vc_total", "vc_remarks"),
                ):
                    sc = _safe_float(nt_cur.get(sc_key))
                    rem = str(nt_cur.get(rem_key) or "").strip()
                    if sc > 0 or rem:
                        reviews_list.append({
                            "reviewer_role": tier,
                            "reviewer_email": "",
                            "total_score": round(sc, 2) if sc > 0 else None,
                            "remarks": rem,
                            "status": str(nt_cur.get("status") or ""),
                        })
            self_t = round(_safe_float(nt_cur.get("self_total")), 2) if nt_cur else 0.0
            final_t = round(
                (
                    _safe_float(nt_cur.get("vc_total"))
                    or _safe_float(nt_cur.get("registrar_total"))
                    or _safe_float(nt_cur.get("ro_total"))
                    or self_t
                ),
                2,
            ) if nt_cur else 0.0
            return {
                "profile": profile,
                "academic_year": selected_year,
                "available_years": available_years,
                "status": str(nt_cur.get("status") or "Not Submitted") if nt_cur else "Not Submitted",
                "form_family": "non_teaching",
                "form_label": "Non-Teaching Appraisal",
                "is_dynamic_form": False,
                "scores": {
                    "self_score": self_t,
                    "self_max": 100.0,
                    "final_score": final_t,
                    "final_pct": round(min(100.0, final_t), 1) if final_t > 0 else 0.0,
                    "part_a": None, "part_b": None, "part_c": None, "part_d": None,
                },
                "dynamic_parts": [],
                "dynamic_sections": [],
                "reviews": reviews_list,
                "proof_count": sum(1 for d in docs if str(d.get("academic_year") or selected_year) == selected_year),
                "year_history": history,
            }

        # Teaching Faculty Dossier
        schools_by_code = {str(s.get("code") or "").strip().lower(): s for s in self._rows(t_schools)}
        sch_obj = schools_by_code.get(school.lower())
        fsd_rows = self._rows(t_fsd)
        fsd_by_family: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        family_labels: Dict[str, str] = {}
        for s in fsd_rows:
            if s.get("is_active") is False:
                continue
            fam = str(s.get("form_family") or "standard").strip()
            fsd_by_family[fam].append(s)
            if fam.startswith("custom_") and fam not in family_labels:
                if s.get("form_label"):
                    family_labels[fam] = str(s["form_label"]).strip()

        decl = next((d for d in decls if str(d.get("academic_year")) == selected_year), None)
        snap_rec = next((s for s in snaps if str(s.get("academic_year")) == selected_year), None)
        snap = (_parse_json(snap_rec.get("payload")) or {}) if snap_rec else {}
        snap_form = snap.get("form") if isinstance(snap.get("form"), dict) else {}
        snap_totals = snap.get("totals") if isinstance(snap.get("totals"), dict) else {}
        yr_csrs = [c for c in csrs if str(c.get("academic_year")) == selected_year]
        yr_revs = [r for r in revs if str(r.get("academic_year")) == selected_year]

        snap_fam = snap.get("form_family") or snap_form.get("form_family") or snap_totals.get("form_family")
        if snap_fam:
            form_family = str(snap_fam).strip()
        elif selected_year == "2025-2026":
            form_family = "creative" if (sch_obj and sch_obj.get("default_form") == "creative") else "standard"
        elif sch_obj and sch_obj.get("default_form"):
            form_family = str(sch_obj["default_form"]).strip()
        else:
            form_family = "standard"

        dyn_secs = sorted(
            [s for s in fsd_by_family.get(form_family, []) if not s.get("storage_table")],
            key=lambda x: (str(x.get("part") or ""), int(x.get("display_order") or 0), str(x.get("code") or "")),
        )
        is_dynamic = bool(form_family not in ("standard", "creative") and (form_family.startswith("custom_") or dyn_secs))
        form_label = (
            family_labels.get(form_family)
            or (sch_obj.get("form_label") if (sch_obj and sch_obj.get("default_form") == form_family and sch_obj.get("form_label")) else None)
            or ("Creative Appraisal" if form_family == "creative" else ("Standard Appraisal" if form_family == "standard" else form_family))
        )

        # Build dynamic section breakdown
        dynamic_sections = []
        dynamic_parts = []
        if is_dynamic:
            rows_by_code: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for cr in yr_csrs:
                rows_by_code[str(cr.get("section_code") or "")].append(cr)

            part_agg: Dict[str, Dict[str, Any]] = {}
            for sec in dyn_secs:
                code = str(sec.get("code") or "")
                pname = str(sec.get("part") or "Part A")
                sec_max = _safe_float(sec.get("max_marks"))
                sec_rows = rows_by_code.get(code, [])
                sec_score = round(sum(_safe_float(r.get("score")) for r in sec_rows), 2)
                if sec_max > 0:
                    sec_score = min(sec_score, sec_max)
                dynamic_sections.append({
                    "code": code,
                    "title": str(sec.get("title") or code),
                    "part": pname,
                    "field_type": str(sec.get("field_type") or "table"),
                    "registrar_part": bool(sec.get("registrar_part")),
                    "row_count": len(sec_rows),
                    "score": sec_score,
                    "max_marks": sec_max,
                })
                if pname not in part_agg:
                    part_agg[pname] = {"part": pname, "score": 0.0, "max": 0.0, "registrar_part": bool(sec.get("registrar_part"))}
                part_agg[pname]["score"] = round(part_agg[pname]["score"] + sec_score, 2)
                part_agg[pname]["max"] = round(part_agg[pname]["max"] + sec_max, 2)

            dynamic_parts = (
                snap_totals["partTotals"]
                if isinstance(snap_totals.get("partTotals"), list) and snap_totals["partTotals"]
                else list(part_agg.values())
            )
            self_max = _safe_float(snap_totals.get("grandMax")) or sum(_safe_float(p.get("max")) for p in dynamic_parts) or 100.0
        elif form_family == "creative":
            self_max = 500.0
        else:
            self_max = 370.0

        self_score = _safe_float(decl.get("grand_total")) if decl else _safe_float(snap_totals.get("grandTotal"))
        if self_score > self_max and not is_dynamic:
            self_max = 575.0

        rev_by_role = {str(r.get("reviewer_role") or "").strip().lower(): r for r in yr_revs}
        tier_order = ("hod", "center_head", "director", "dean", "registrar", "vc")
        reviews_list = []
        for role_k in tier_order:
            r = rev_by_role.get(role_k)
            if not r:
                continue
            sc = _safe_float(r.get("part_d_score") if role_k == "registrar" else r.get("total_score"))
            reviews_list.append({
                "reviewer_role": role_k.replace("_", " ").title() if role_k != "vc" else "VC",
                "reviewer_email": str(r.get("reviewer_email") or ""),
                "total_score": round(sc, 2) if sc > 0 else None,
                "remarks": str(r.get("remarks") or r.get("comments") or r.get("feedback") or "").strip(),
                "status": str(r.get("status") or ""),
                "updated_at": str(r.get("updated_at") or r.get("created_at") or ""),
            })

        latest_rev = next(
            (
                _safe_float(rev_by_role[rk].get("total_score"))
                for rk in ("vc", "dean", "director", "center_head", "hod")
                if rk in rev_by_role and _safe_float(rev_by_role[rk].get("total_score")) > 0
            ),
            None,
        )
        final_score = latest_rev if latest_rev is not None else self_score
        final_pct = round(min(100.0, (final_score / self_max) * 100.0), 1) if (self_max > 0 and final_score > 0) else 0.0
        status = str(decl.get("status")) if decl and decl.get("status") else ("Draft" if snap else "Not Submitted")

        # Multi-year history
        year_history = []
        for yr in available_years:
            d_y = next((d for d in decls if str(d.get("academic_year")) == yr), None)
            r_y = {str(r.get("reviewer_role") or "").strip().lower(): r for r in revs if str(r.get("academic_year")) == yr}
            s_y_rec = next((s for s in snaps if str(s.get("academic_year")) == yr), None)
            s_y = (_parse_json(s_y_rec.get("payload")) or {}) if s_y_rec else {}
            s_y_tot = s_y.get("totals") if isinstance(s_y.get("totals"), dict) else {}
            self_y = _safe_float(d_y.get("grand_total")) if d_y else _safe_float(s_y_tot.get("grandTotal"))
            rev_y = next(
                (
                    _safe_float(r_y[rk].get("total_score"))
                    for rk in ("vc", "dean", "director", "center_head", "hod")
                    if rk in r_y and _safe_float(r_y[rk].get("total_score")) > 0
                ),
                None,
            )
            year_history.append({
                "academic_year": yr,
                "status": str(d_y.get("status") or "Draft") if d_y else ("Draft" if s_y else "Not Submitted"),
                "self_score": round(self_y, 2),
                "final_score": round(rev_y if rev_y is not None else self_y, 2),
                "form_label": str(s_y_tot.get("form_family") or s_y.get("form_family") or ("Standard" if yr == "2025-2026" else form_family)),
            })

        return {
            "profile": profile,
            "academic_year": selected_year,
            "available_years": available_years,
            "status": status,
            "part_d_status": str(decl.get("part_d_status") or "pending") if decl else "pending",
            "form_family": form_family,
            "form_label": form_label,
            "is_dynamic_form": is_dynamic,
            "band": _performance_band(final_pct, status),
            "scores": {
                "self_score": round(self_score, 2),
                "self_max": round(self_max, 1),
                "final_score": round(final_score, 2),
                "final_pct": final_pct,
                "part_a": round(_safe_float((decl or {}).get("part_a_total") or snap_totals.get("partATotal")), 2) if (decl or snap_totals) else None,
                "part_b": round(_safe_float((decl or {}).get("part_b_total") or snap_totals.get("partBTotal")), 2) if (decl or snap_totals) else None,
                "part_c": round(_safe_float((decl or {}).get("part_c_total") or snap_totals.get("partCTotal")), 2) if (decl or snap_totals) else None,
                "part_d": round(_safe_float((decl or {}).get("part_d_total") or snap_totals.get("partDTotal")), 2) if (decl or snap_totals) else None,
            },
            "dynamic_parts": dynamic_parts,
            "dynamic_sections": dynamic_sections,
            "reviews": reviews_list,
            "proof_count": sum(1 for d in docs if str(d.get("academic_year") or selected_year) == selected_year),
            "year_history": year_history,
        }

    def get_dynamic_forms_report(
        self,
        academic_year: Optional[str] = None,
        form_family: Optional[str] = None,
        allowed_schools: Optional[List[str]] = None,
        forced_department: Optional[str] = None,
        scope: str = "all",
        scope_label: str = "All University",
    ) -> Dict[str, Any]:
        """Dedicated Dynamic Form Builder analytics: section-by-section scores, completion & faculty matrix."""
        allowed_schools_lower = (
            {str(s).strip().lower() for s in allowed_schools if s}
            if allowed_schools is not None
            else None
        )
        forced_dept_lower = (forced_department or "").strip().lower()
        t_users = self._table("faculty_profiles", "users")
        t_schools = self._table("schools")
        t_configs = self._table("appraisal_config", "appraisal_configs")
        t_decls = self._table("declarations")
        t_revs = self._table("appraisal_reviews")
        t_snaps = self._table("appraisal_snapshots")
        t_fsd = self._table("form_section_definitions")
        t_csr = self._table("custom_section_rows")
        t_docs = self._table("appraisal_documents")

        users_raw = self._rows(t_users)
        schools_raw = self._rows(t_schools)
        configs_raw = self._rows(t_configs)
        decls_raw = self._rows(t_decls)
        revs_raw = self._rows(t_revs)
        snaps_raw = self._rows(t_snaps)
        fsd_raw = self._rows(t_fsd)
        csr_raw = self._rows(t_csr)
        docs_raw = self._rows(t_docs)

        # Resolve available years
        year_set = set()
        open_year = None
        for c in configs_raw:
            yr = c.get("academic_year")
            if yr:
                year_set.add(str(yr))
                if c.get("is_open"):
                    open_year = str(yr)
        for coll in (decls_raw, snaps_raw, csr_raw):
            for r in coll:
                if r.get("academic_year"):
                    year_set.add(str(r["academic_year"]))
        available_years = sorted(year_set, reverse=True)
        selected_year = (
            academic_year
            if (academic_year and academic_year != "all")
            else (open_year or (available_years[0] if available_years else "2026-2027"))
        )

        # Group custom form definitions
        custom_defs: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        family_labels: Dict[str, str] = {}
        for s in fsd_raw:
            if s.get("is_active") is False:
                continue
            fam = str(s.get("form_family") or "").strip()
            if not fam or fam in ("standard", "creative"):
                continue
            if s.get("storage_table"):
                continue
            custom_defs[fam].append(s)
            if fam not in family_labels and s.get("form_label"):
                family_labels[fam] = str(s["form_label"]).strip()

        schools_by_family: Dict[str, List[str]] = defaultdict(list)
        schools_by_code: Dict[str, Dict[str, Any]] = {}
        for sc in schools_raw:
            code = str(sc.get("code") or "").strip()
            df = str(sc.get("default_form") or "").strip()
            if code:
                schools_by_code[code.lower()] = sc
            if df and df not in ("standard", "creative"):
                if code:
                    schools_by_family[df].append(code)
                if df not in family_labels and sc.get("form_label"):
                    family_labels[df] = str(sc["form_label"]).strip()

        # Index declarations, snapshots, reviews, custom rows & docs for selected_year
        decl_map = {
            str(d.get("faculty_email") or "").strip().lower(): d
            for d in decls_raw
            if str(d.get("academic_year") or "") == selected_year
        }
        snap_map: Dict[str, Dict[str, Any]] = {}
        for sn in snaps_raw:
            if str(sn.get("academic_year") or "") != selected_year:
                continue
            em = str(sn.get("faculty_email") or "").strip().lower()
            p = _parse_json(sn.get("payload"))
            if em and isinstance(p, dict):
                snap_map[em] = p

        rev_map: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)
        for rv in revs_raw:
            if str(rv.get("academic_year") or "") != selected_year:
                continue
            em = str(rv.get("faculty_email") or "").strip().lower()
            rr = str(rv.get("reviewer_role") or "").strip().lower()
            if em and rr:
                rev_map[em][rr] = rv

        csr_by_email: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for cr in csr_raw:
            if str(cr.get("academic_year") or "") != selected_year:
                continue
            em = str(cr.get("faculty_email") or "").strip().lower()
            if em:
                csr_by_email[em].append(cr)

        doc_counts: Dict[str, int] = defaultdict(int)
        for d in docs_raw:
            if str(d.get("academic_year") or selected_year) != selected_year:
                continue
            em = str(d.get("faculty_email") or d.get("uploaded_by") or "").strip().lower()
            if em:
                doc_counts[em] += 1

        all_families = sorted(set(custom_defs.keys()) | set(schools_by_family.keys()))
        forms_catalog = []
        faculty_by_family: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

        for u in users_raw:
            em = str(u.get("email") or "").strip().lower()
            role = str(u.get("appraisal_role") or "").strip().lower()
            if not em or role in ("admin", "super_admin", "hr", "vc") or role in NON_TEACHING_ROLES:
                continue
            sch = str(u.get("school") or "")
            dept = str(u.get("department") or "")
            if allowed_schools_lower is not None and sch.strip().lower() not in allowed_schools_lower:
                continue
            if forced_dept_lower and dept.strip().lower() != forced_dept_lower:
                continue
            sch_obj = schools_by_code.get(sch.lower())
            snap = snap_map.get(em, {})
            snap_form = snap.get("form") if isinstance(snap.get("form"), dict) else {}
            snap_tot = snap.get("totals") if isinstance(snap.get("totals"), dict) else {}
            eff_fam = str(
                snap.get("form_family")
                or snap_form.get("form_family")
                or snap_tot.get("form_family")
                or (sch_obj.get("default_form") if (sch_obj and selected_year != "2025-2026") else "")
                or ""
            ).strip()
            if eff_fam and eff_fam not in ("standard", "creative"):
                if role == "faculty" or em in decl_map or em in snap_map:
                    faculty_by_family[eff_fam].append(u)

        for fam in all_families:
            secs = custom_defs.get(fam, [])
            total_max = round(sum(_safe_float(s.get("max_marks")) for s in secs), 1)
            f_users = faculty_by_family.get(fam, [])
            submitted = sum(1 for u in f_users if str(u.get("email") or "").strip().lower() in decl_map)
            forms_catalog.append({
                "form_family": fam,
                "label": family_labels.get(fam) or fam,
                "schools": sorted(schools_by_family.get(fam, [])),
                "section_count": len(secs),
                "total_max_marks": total_max,
                "faculty_count": len(f_users),
                "submitted_count": submitted,
            })

        selected_family = (
            form_family
            if (form_family and form_family != "all" and form_family in all_families)
            else (all_families[0] if all_families else None)
        )

        if not selected_family:
            return {
                "academic_year": selected_year,
                "available_years": available_years,
                "selected_form": None,
                "forms_catalog": [],
                "kpis": {"total_faculty": 0, "submitted": 0, "drafts": 0, "section_count": 0, "total_max_marks": 0.0, "avg_pct": 0.0, "total_entries": 0},
                "parts_summary": [],
                "sections_summary": [],
                "faculty_matrix": [],
            }

        secs_sorted = sorted(
            custom_defs.get(selected_family, []),
            key=lambda x: (str(x.get("part") or ""), int(x.get("display_order") or 0), str(x.get("code") or "")),
        )
        total_max_marks = round(sum(_safe_float(s.get("max_marks")) for s in secs_sorted), 1) or 100.0
        target_users = faculty_by_family.get(selected_family, [])

        # Per-section aggregation + faculty matrix
        sec_stats: Dict[str, Dict[str, Any]] = {}
        for s in secs_sorted:
            code = str(s.get("code") or "")
            sec_stats[code] = {
                "code": code,
                "title": str(s.get("title") or code),
                "part": str(s.get("part") or "Part A"),
                "field_type": str(s.get("field_type") or "table"),
                "max_marks": round(_safe_float(s.get("max_marks")), 1),
                "registrar_part": bool(s.get("registrar_part")),
                "faculty_filled": 0,
                "total_rows": 0,
                "_scores": [],
            }

        faculty_matrix = []
        total_entries = 0
        for u in target_users:
            em = str(u.get("email") or "").strip().lower()
            decl = decl_map.get(em)
            snap = snap_map.get(em, {})
            snap_tot = snap.get("totals") if isinstance(snap.get("totals"), dict) else {}
            revs = rev_map.get(em, {})
            u_csrs = csr_by_email.get(em, [])

            rows_by_code: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for cr in u_csrs:
                rows_by_code[str(cr.get("section_code") or "")].append(cr)

            sec_scores: Dict[str, float] = {}
            u_rows_total = 0
            for s in secs_sorted:
                code = str(s.get("code") or "")
                s_rows = rows_by_code.get(code, [])
                s_max = _safe_float(s.get("max_marks"))
                raw_sum = round(sum(_safe_float(r.get("score")) for r in s_rows), 2)
                capped = min(raw_sum, s_max) if s_max > 0 else raw_sum
                sec_scores[code] = capped
                u_rows_total += len(s_rows)
                if s_rows:
                    sec_stats[code]["faculty_filled"] += 1
                    sec_stats[code]["total_rows"] += len(s_rows)
                    sec_stats[code]["_scores"].append(capped)
            total_entries += u_rows_total

            self_score = _safe_float(decl.get("grand_total")) if decl else _safe_float(snap_tot.get("grandTotal"))
            if self_score <= 0 and sec_scores:
                self_score = round(sum(sec_scores.values()), 2)
            latest_rev = next(
                (
                    _safe_float(revs[rk].get("total_score"))
                    for rk in ("vc", "dean", "director", "center_head", "hod")
                    if rk in revs and _safe_float(revs[rk].get("total_score")) > 0
                ),
                None,
            )
            final_score = latest_rev if latest_rev is not None else self_score
            final_pct = round(min(100.0, (final_score / total_max_marks) * 100.0), 1) if (total_max_marks > 0 and final_score > 0) else 0.0
            status = str(decl.get("status")) if decl and decl.get("status") else ("Draft" if (snap or u_csrs) else "Not Submitted")

            faculty_matrix.append({
                "email": em,
                "full_name": str(u.get("full_name") or em),
                "employee_id": str(u.get("employee_id") or ""),
                "school": str(u.get("school") or "Unassigned"),
                "department": str(u.get("department") or "—"),
                "status": status,
                "section_scores": sec_scores,
                "total_rows": u_rows_total,
                "self_score": round(self_score, 2),
                "self_max": total_max_marks,
                "final_score": round(final_score, 2),
                "final_pct": final_pct,
                "proof_count": doc_counts.get(em, 0),
            })

        faculty_matrix.sort(key=lambda r: (-r["final_pct"], r["full_name"]))

        sections_summary = []
        parts_agg: Dict[str, Dict[str, Any]] = {}
        n_fac = len(target_users)
        for st in sec_stats.values():
            scores_list = st.pop("_scores")
            avg_sc = round(sum(scores_list) / len(scores_list), 2) if scores_list else 0.0
            max_seen = round(max(scores_list), 2) if scores_list else 0.0
            st["avg_score"] = avg_sc
            st["max_score_seen"] = max_seen
            st["avg_pct"] = round((avg_sc / st["max_marks"]) * 100.0, 1) if st["max_marks"] > 0 else 0.0
            st["completion_pct"] = round((st["faculty_filled"] / n_fac) * 100.0, 1) if n_fac > 0 else 0.0
            sections_summary.append(st)

            pname = st["part"]
            if pname not in parts_agg:
                parts_agg[pname] = {
                    "part": pname, "section_count": 0, "max_marks": 0.0,
                    "avg_score": 0.0, "registrar_part": st["registrar_part"],
                }
            parts_agg[pname]["section_count"] += 1
            parts_agg[pname]["max_marks"] = round(parts_agg[pname]["max_marks"] + st["max_marks"], 1)
            parts_agg[pname]["avg_score"] = round(parts_agg[pname]["avg_score"] + avg_sc, 2)

        parts_summary = []
        for p in parts_agg.values():
            p["avg_pct"] = round((p["avg_score"] / p["max_marks"]) * 100.0, 1) if p["max_marks"] > 0 else 0.0
            parts_summary.append(p)

        submitted_n = sum(1 for r in faculty_matrix if r["status"].lower() not in ("not submitted", "draft"))
        drafts_n = sum(1 for r in faculty_matrix if r["status"].lower() == "draft")
        pcts = [r["final_pct"] for r in faculty_matrix if r["final_pct"] > 0]

        return {
            "academic_year": selected_year,
            "available_years": available_years,
            "access_scope": {
                "scope": scope,
                "scope_label": scope_label,
                "allowed_schools": allowed_schools,
                "forced_department": forced_department,
            },
            "selected_form": {
                "form_family": selected_family,
                "label": family_labels.get(selected_family) or selected_family,
                "schools": sorted(schools_by_family.get(selected_family, [])),
            },
            "forms_catalog": forms_catalog,
            "kpis": {
                "total_faculty": n_fac,
                "submitted": submitted_n,
                "drafts": drafts_n,
                "section_count": len(sections_summary),
                "total_max_marks": total_max_marks,
                "avg_pct": round(sum(pcts) / len(pcts), 1) if pcts else 0.0,
                "total_entries": total_entries,
            },
            "parts_summary": parts_summary,
            "sections_summary": sections_summary,
            "faculty_matrix": faculty_matrix,
        }
