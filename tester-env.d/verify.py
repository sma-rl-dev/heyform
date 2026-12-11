#!/usr/bin/env python3
"""HeyForm seed verifier: asserts deterministic seed state via GraphQL + mongo.

Usage: verify.py [--port 9157] [--email ...] [--password ...]
Exits 0 when all checks pass, 1 with a failure list otherwise.
"""
import argparse
import json
import os
import subprocess
import sys
import urllib.request

EXPECTED_FORMS = {"Customer Satisfaction Survey": "published",
                  "Contact Us": "published",
                  "Workshop Interests": "published",
                  "Product Feedback Scale": "published",
                  "Product Launch RSVP": "draft",
                  "Old Newsletter Signup": "trashed"}


def gql(base, op, query, variables, cookies="", device="tester-env-verify"):
    body = json.dumps(
        {"operationName": op, "query": query, "variables": variables}).encode()
    headers = {"Content-Type": "application/json", "X-Device-Id": device}
    if cookies:
        headers["Cookie"] = cookies
    req = urllib.request.Request(base + "/graphql", data=body, headers=headers,
                                 method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp), resp.headers.get_all("Set-Cookie") or []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="9157")
    ap.add_argument("--email", default="tester@example.com")
    ap.add_argument("--password", default="SmokePass123!")
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    failures = []

    def check(name, cond, detail=""):
        print(("PASS " if cond else "FAIL ") + name + (f" ({detail})" if detail else ""))
        if not cond:
            failures.append(name)

    # 1. readiness
    try:
        with urllib.request.urlopen(base + "/health/ready", timeout=15) as r:
            ready = json.load(r)
        check("ready", ready.get("status") == "ok", json.dumps(ready.get("checks", {})))
    except Exception as e:  # noqa: BLE001
        check("ready", False, str(e)[:200])
        print("FAILURES: " + ", ".join(failures))
        return 1

    # 2. login (jar reused for all authenticated checks below)
    try:
        _, set_cookies = gql(base, "login",
                             "query login($input: LoginInput!) { login(input: $input) }",
                             {"input": {"email": args.email, "password": args.password}})
        jar = "; ".join(c.split(";", 1)[0] for c in set_cookies)
        check("login", "HEYFORM_SESSION=" in jar, args.email)
    except Exception as e:  # noqa: BLE001
        check("login", False, str(e)[:200])
        print("FAILURES: " + ", ".join(failures))
        return 1

    def q(op, query, variables):
        out, _ = gql(base, op, query, variables, jar, device="tester-env-verify")
        if out.get("errors"):
            raise RuntimeError(f"{op}: {json.dumps(out['errors'])[:300]}")
        return out["data"]

    # 2b. email-verified gate: LoginGuard (Workspace/index.tsx) calls
    # query userDetail and redirects any !isEmailVerified user to
    # /verify-email. Assert the exact field the guard reads.
    me = q(None,
           "query userDetail { userDetail { id email isEmailVerified } }", {})["userDetail"]
    check("email-verified", me.get("isEmailVerified") is True,
          f"{me.get('email')} isEmailVerified={me.get('isEmailVerified')}")

    # 3. workspace / project names
    teams = q(None, "query teams { teams { id name projects { id name } } }", {})["teams"]
    check("workspace", teams and teams[0]["name"] == "Acme Feedback",
          teams[0]["name"] if teams else "no teams")
    if not teams:
        print("FAILURES: " + ", ".join(failures))
        return 1
    team_id, project_id = teams[0]["id"], teams[0]["projects"][0]["id"]
    check("project", teams[0]["projects"][0]["name"] == "Website",
          teams[0]["projects"][0]["name"])

    # 4. form names + statuses through the app API
    normal = {f["name"]: f for f in q(
        None, "query forms($input: FormsInput!) { forms(input: $input) { id name status } }",
        {"input": {"projectId": project_id, "status": 1}})["forms"]}
    trashed = {f["name"]: f for f in q(
        None, "query forms($input: FormsInput!) { forms(input: $input) { id name status } }",
        {"input": {"projectId": project_id, "status": 2}})["forms"]}
    check("form-count", len(normal) == 5 and len(trashed) == 1,
          f"normal={sorted(normal)} trashed={sorted(trashed)}")
    recent = {f["name"]: f for f in q(
        None, "query teamRecentForms($input: RecentFormsInput!) { teamRecentForms(input: $input) { id name isDraft submissionCount } }",
        {"input": {"teamId": team_id}})["teamRecentForms"]}
    fid = {**normal, **trashed}
    for name, want in EXPECTED_FORMS.items():
        got = ("trashed" if name in trashed
               else ("draft" if recent.get(name, {}).get("isDraft") else "published"))
        check(f"form:{name}", name in fid and got == want, got)

    # 5. CSAT detail: 6 published fields, logic, variable, active
    csat = fid.get("Customer Satisfaction Survey", {}).get("id", "")
    detail = q(None,
               "query formDetail($input: FormDetailInput!) { formDetail(input: $input) { id name submissionCount logics variables settings { active } } }",
               {"input": {"formId": csat}})["formDetail"] if csat else {}
    pub = q(None, "query publicForm($input: FormDetailInput!) { publicForm(input: $input) { id fields { id kind } settings { active locale } } }",
            {"input": {"formId": csat}})["publicForm"] if csat else {}
    check("csat-fields", len(pub.get("fields", [])) == 6,
          f"{len(pub.get('fields', []))} fields")
    check("csat-active", detail.get("settings", {}).get("active") is True, "active=true")
    check("csat-locale", pub.get("settings", {}).get("locale") == "de",
          f"locale={pub.get('settings', {}).get('locale')}")
    check("csat-logic", (detail.get("logics") or [{}])[0].get("fieldId") == "csat_recommend",
          json.dumps(detail.get("logics", []))[:120])
    check("csat-variable", detail.get("variables") == [
        {"id": "var_csat_year", "name": "survey_year", "kind": "string", "value": "2026"}],
        json.dumps(detail.get("variables", []))[:120])

    # 6. submissions: CSAT 2 (1 starred), Contact 1
    csat_subs = q(None,
                  "query submissions($input: SubmissionsInput!) { submissions(input: $input) { total submissions { id category } } }",
                  {"input": {"formId": csat}})["submissions"] if csat else {}
    contact_id = fid.get("Contact Us", {}).get("id", "")
    ct_subs = q(None,
                "query submissions($input: SubmissionsInput!) { submissions(input: $input) { total submissions { id } } }",
                {"input": {"formId": contact_id}})["submissions"] if contact_id else {}
    cats = sorted(s["category"] for s in csat_subs.get("submissions", []))
    check("csat-submissions", csat_subs.get("total") == 2 and cats == ["inbox", "starred"],
          f"total={csat_subs.get('total')} cats={cats}")
    check("contact-submissions", ct_subs.get("total") == 1,
          f"total={ct_subs.get('total')}")

    # 6b. Workshop Interests: published, exact question order, optional
    # multi-choice (allowMultiple, min 1, not required), no logic, no submissions.
    ws_id = fid.get("Workshop Interests", {}).get("id", "")
    ws_pub = q(None, "query publicForm($input: FormDetailInput!) { publicForm(input: $input) { id fields { id kind validations properties } settings { active } } }",
               {"input": {"formId": ws_id}})["publicForm"] if ws_id else {}
    ws_fields = ws_pub.get("fields", [])
    ws_by_id = {f["id"]: f for f in ws_fields}
    check("workshop-fields",
          [f["id"] for f in ws_fields] == ["ws_name", "ws_topics", "ws_email", "ws_done"]
          and [f["kind"] for f in ws_fields] == ["short_text", "multiple_choice", "email", "thank_you"],
          json.dumps([{"id": f["id"], "kind": f["kind"]} for f in ws_fields]))
    check("workshop-active", ws_pub.get("settings", {}).get("active") is True, "active=true")
    ws_topics = ws_by_id.get("ws_topics", {})
    check("workshop-optional-choice",
          (ws_topics.get("validations") or {}).get("required") is False
          and (ws_topics.get("validations") or {}).get("min") == 1
          and (ws_topics.get("properties") or {}).get("allowMultiple") is True
          and [c["id"] for c in (ws_topics.get("properties") or {}).get("choices", [])]
          == ["ws_design", "ws_engineering", "ws_product"],
          json.dumps({"validations": ws_topics.get("validations"),
                      "properties": ws_topics.get("properties")})[:200])
    check("workshop-required-ends",
          (ws_by_id.get("ws_name", {}).get("validations") or {}).get("required") is True
          and (ws_by_id.get("ws_email", {}).get("validations") or {}).get("required") is True,
          "name+email required")
    ws_detail = q(None,
                  "query formDetail($input: FormDetailInput!) { formDetail(input: $input) { id logics } }",
                  {"input": {"formId": ws_id}})["formDetail"] if ws_id else {}
    check("workshop-no-logic", not ws_detail.get("logics"), json.dumps(ws_detail.get("logics", []))[:80])
    ws_subs = q(None,
                "query submissions($input: SubmissionsInput!) { submissions(input: $input) { total } }",
                {"input": {"formId": ws_id}})["submissions"] if ws_id else {}
    check("workshop-no-submissions", ws_subs.get("total") == 0,
          f"total={ws_subs.get('total')}")

    # 6c. Product Feedback Scale: published, single 7-point opinion_scale,
    # exactly one submission answering 6.
    fb_id = fid.get("Product Feedback Scale", {}).get("id", "")
    fb_pub = q(None, "query publicForm($input: FormDetailInput!) { publicForm(input: $input) { id fields { id kind validations properties } settings { active } } }",
               {"input": {"formId": fb_id}})["publicForm"] if fb_id else {}
    fb_fields = fb_pub.get("fields", [])
    fb_by_id = {f["id"]: f for f in fb_fields}
    check("feedback-fields",
          [f["id"] for f in fb_fields] == ["fb_score", "fb_done"]
          and [f["kind"] for f in fb_fields] == ["opinion_scale", "thank_you"],
          json.dumps([{"id": f["id"], "kind": f["kind"]} for f in fb_fields]))
    check("feedback-scale",
          (fb_by_id.get("fb_score", {}).get("properties") or {}).get("total") == 7
          and (fb_by_id.get("fb_score", {}).get("properties") or {}).get("start") == 1,
          json.dumps(fb_by_id.get("fb_score", {}).get("properties")))
    fb_subs = q(None,
                "query submissions($input: SubmissionsInput!) { submissions(input: $input) { total submissions { id answers } } }",
                {"input": {"formId": fb_id}})["submissions"] if fb_id else {}
    fb_answers = (fb_subs.get("submissions", [{}])[0].get("answers", [])
                  if fb_subs.get("total") == 1 else [])
    fb_score = [a["value"] for a in fb_answers if a.get("id") == "fb_score"]
    check("feedback-submission", fb_subs.get("total") == 1 and fb_score == [6],
          f"total={fb_subs.get('total')} score={fb_score}")

    # 7. report + analytics derived from the submissions
    report = q(None,
               "query formReport($input: FormDetailInput!) { formReport(input: $input) { responses { id count average } } }",
               {"input": {"formId": csat}})["formReport"] if csat else {}
    by_id = {r["id"]: r for r in report.get("responses", [])}
    check("report", by_id.get("csat_score", {}).get("count") == 2
          and by_id.get("csat_score", {}).get("average") == 4.5,
          json.dumps(by_id.get("csat_score", {})))
    analytic = q(None,
                 "query formAnalytic($input: FormAnalyticInput!) { formAnalytic(input: $input) { totalVisits { value } submissionCount { value } completeRate { value } } }",
                 {"input": {"formId": csat, "range": "7d"}})["formAnalytic"] if csat else {}
    check("analytic", analytic.get("submissionCount", {}).get("value") == 2
          and analytic.get("totalVisits", {}).get("value", 0) >= 2
          and analytic.get("completeRate", {}).get("value", 0) > 0,
          json.dumps(analytic))

    # 8. dashboard overview reflects the seed
    over = q(None, "query teamOverview($input: TeamDetailInput!) { teamOverview(input: $input) { memberCount formCount submissionQuota } }",
             {"input": {"teamId": team_id}})["teamOverview"]
    check("overview", over.get("formCount") == 6 and over.get("submissionQuota") == 4,
          json.dumps(over))

    # 9. mongo determinism spot-check (stable names/ids, no orphans)
    mongo = subprocess.run(
        ["docker", "exec", os.environ.get("MONGO_CONTAINER", "tester-env-heyform-mongo-1"), "mongo", "--quiet", "--eval",
         'var dbx=db.getSiblingDB("heyform"); print(JSON.stringify({'
         'forms:dbx.formmodels.count(),subs:dbx.submissionmodels.count(),'
         'dupes:dbx.formmodels.aggregate([{$group:{_id:"$name",n:{$sum:1}}},{$match:{n:{$gt:1}}}]).toArray().length}));'],
        capture_output=True, text=True)
    try:
        counts = json.loads(mongo.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        counts = {}
    check("mongo-counts", counts.get("forms") == 6 and counts.get("subs") == 4
          and counts.get("dupes", 1) == 0, json.dumps(counts))

    print("ALL CHECKS PASSED" if not failures else "FAILURES: " + ", ".join(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
