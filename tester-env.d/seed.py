#!/usr/bin/env python3
"""HeyForm deterministic seed (prospect draft; moves to apps/heyform with tester-env).

Builds the smallest coherent form-builder QA state via the app's own GraphQL
API (no browser clicks, no random data):

  workspace "Acme Feedback" (project "Website")
    + "Customer Satisfaction Survey"  (published, active, logic + 2 submissions)
    + "Contact Us"                    (published, active, 1 submission)
    + "Workshop Interests"            (published, active, optional multi-choice, 0 submissions)
    + "Product Feedback Scale"        (published, active, 7-point scale, 1 submission)
    + "Product Launch RSVP"           (draft, never published)
    + "Old Newsletter Signup"         (trashed)

Fixed creds: tester@example.com / SmokePass123! (verified user, reused).
Fixed ids: deterministic nanoid-style form ids + field ids below.
Idempotent: wipes prior seed forms/submissions for this workspace, then rebuilds.

Usage: seed.py [--port 9157] [--email ...] [--password ...] [--name ...]
Prints JSON summary to stdout; exits non-zero on failure.
"""
import argparse
import json
import os
import sys
import urllib.request

SEED_FORMS = [
    {"key": "csat", "name": "Customer Satisfaction Survey", "status": "published"},
    {"key": "contact", "name": "Contact Us", "status": "published"},
    {"key": "workshop", "name": "Workshop Interests", "status": "published"},
    {"key": "feedback", "name": "Product Feedback Scale", "status": "published"},
    {"key": "rsvp", "name": "Product Launch RSVP", "status": "draft"},
    {"key": "news", "name": "Old Newsletter Signup", "status": "trashed"},
]

# Interactive/question field kinds per shared-types-enums; thank_you closes each form.
CSAT_DRAFTS = [
    {"id": "csat_name", "title": ["Full name"], "kind": "full_name",
     "validations": {"required": True}},
    {"id": "csat_email", "title": ["Work email"], "kind": "email",
     "validations": {"required": True}},
    {"id": "csat_score", "title": ["How satisfied are you?"], "kind": "opinion_scale",
     "validations": {"required": True}, "properties": {"total": 5, "start": 1}},
    {"id": "csat_recommend", "title": ["Would you recommend us?"], "kind": "yes_no",
     "validations": {"required": True},
     "properties": {"choices": [{"id": "csat_yes", "label": "Yes"},
                                {"id": "csat_no", "label": "No"}]}},
    {"id": "csat_comment", "title": ["Anything we should improve?"], "kind": "long_text",
     "validations": {"required": False}},
    {"id": "csat_done", "title": ["Thank you!"],
     "description": ["Thanks for sharing your feedback."],
     "kind": "thank_you"},
]

CONTACT_DRAFTS = [
    {"id": "ct_name", "title": ["Your name"], "kind": "short_text",
     "validations": {"required": True}},
    {"id": "ct_email", "title": ["Email address"], "kind": "email",
     "validations": {"required": True}},
    {"id": "ct_topic", "title": ["Topic"], "kind": "multiple_choice",
     "validations": {"required": True},
     "properties": {"allowMultiple": False,
                    "choices": [{"id": "ct_billing", "label": "Billing"},
                                {"id": "ct_support", "label": "Support"},
                                {"id": "ct_other", "label": "Other"}]}},
    {"id": "ct_msg", "title": ["Message"], "kind": "long_text",
     "validations": {"required": True}},
    {"id": "ct_done", "title": ["Thank you!"],
     "description": ["We will reply within two business days."],
     "kind": "thank_you"},
]

RSVP_DRAFTS = [
    {"id": "rsvp_name", "title": ["Full name"], "kind": "full_name",
     "validations": {"required": True}},
    {"id": "rsvp_guests", "title": ["Number of guests"], "kind": "number",
     "validations": {"required": True, "min": 1, "max": 6}},
    {"id": "rsvp_done", "title": ["Thank you!"],
     "description": ["We look forward to seeing you."],
     "kind": "thank_you"},
]

NEWS_DRAFTS = [
    {"id": "nw_email", "title": ["Email address"], "kind": "email",
     "validations": {"required": True}},
    {"id": "nw_done", "title": ["Thank you!"],
     "description": ["You are on the list."],
     "kind": "thank_you"},
]

WORKSHOP_DRAFTS = [
    {"id": "ws_name", "title": ["Full name"], "kind": "short_text",
     "validations": {"required": True}},
    {"id": "ws_topics", "title": ["Which topics interest you?"], "kind": "multiple_choice",
     "validations": {"required": False, "min": 1},
     "properties": {"allowMultiple": True,
                    "choices": [{"id": "ws_design", "label": "Design"},
                                {"id": "ws_engineering", "label": "Engineering"},
                                {"id": "ws_product", "label": "Product"}]}},
    {"id": "ws_email", "title": ["Email address"], "kind": "email",
     "validations": {"required": True}},
    {"id": "ws_done", "title": ["Thank you!"],
     "description": ["Thanks for telling us your interests."],
     "kind": "thank_you"},
]

FEEDBACK_DRAFTS = [
    {"id": "fb_score", "title": ["How would you rate our product?"], "kind": "opinion_scale",
     "validations": {"required": True}, "properties": {"total": 7, "start": 1}},
    {"id": "fb_done", "title": ["Thank you!"],
     "description": ["Thanks for your rating."],
     "kind": "thank_you"},
]

CSAT_LOGIC = [
    {"fieldId": "csat_recommend",
     "payloads": [{"id": "csat_logic_yes",
                   "condition": {"comparison": "is", "expected": "csat_yes"},
                   "action": {"kind": "navigate", "fieldId": "csat_comment"}}]}
]

CSAT_VARIABLES = [{"id": "var_csat_year", "name": "survey_year", "kind": "string",
                   "value": "2026"}]

CSAT_SUBMISSIONS = [
    {"csat_name": {"firstName": "Ada", "lastName": "Lovelace"},
     "csat_email": "ada@example.com", "csat_score": 5,
     "csat_recommend": "csat_yes", "csat_comment": "Fast, friendly support."},
    {"csat_name": {"firstName": "Grace", "lastName": "Hopper"},
     "csat_email": "grace@example.com", "csat_score": 4,
     "csat_recommend": "csat_yes", "csat_comment": "Docs could use more examples."},
]

CONTACT_SUBMISSIONS = [
    {"ct_name": "Alan Turing", "ct_email": "alan@example.com",
     "ct_topic": {"value": ["ct_support"], "other": ""},
     "ct_msg": "How do I reset my workspace?"},
]

FEEDBACK_SUBMISSIONS = [
    {"fb_score": 6},
]


class Api:
    def __init__(self, base, device="tester-env-seed", mongo=None):
        self.base = base
        self.device = device
        # The CLI exports the RUN_ID-scoped MONGO_CONTAINER
        # (<compose project>-mongo-1); the default-project container only
        # exists for a manual `--run-id default` deploy.
        self.mongo = mongo if mongo is not None else os.environ.get("MONGO_CONTAINER", "tester-env-heyform-mongo-1")
        self.cookies = {}

    def _headers(self, anon=None):
        h = {"Content-Type": "application/json", "X-Device-Id": self.device}
        if self.cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if anon:
            h["X-Anonymous-Id"] = anon
        return h

    def gql(self, op, query, variables, anon=None):
        body = json.dumps(
            {"operationName": op, "query": query, "variables": variables}).encode()
        req = urllib.request.Request(self.base + "/graphql", data=body,
                                     headers=self._headers(anon), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                for morsel in resp.headers.get_all("Set-Cookie") or []:
                    kv = morsel.split(";", 1)[0]
                    if "=" in kv:
                        k, v = kv.split("=", 1)
                        self.cookies[k.strip()] = v.strip()
                return json.load(resp)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"GraphQL HTTP {e.code}: {e.read().decode()[:500]}")

    def mongo_eval(self, js):
        import subprocess
        r = subprocess.run(["docker", "exec", self.mongo, "mongo", "--quiet",
                            "--eval", js], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"mongo eval failed: {r.stderr[:300]}")
        return r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""

    def check(self, op, query, variables, anon=None):
        out = self.gql(op, query, variables, anon=anon)
        if out.get("errors"):
            raise RuntimeError(f"{op or 'gql'} failed: {json.dumps(out['errors'])[:600]}")
        return out["data"]


def ensure_user(api, email, password, name):
    out = api.gql("signUp",
                  "mutation signUp($input: SignUpInput!) { signUp(input: $input) }",
                  {"input": {"name": name, "email": email, "password": password}})
    if out.get("errors"):
        msg = json.dumps(out["errors"])
        if "already exist" not in msg:
            raise RuntimeError(f"signUp failed: {msg[:400]}")
    api.check("login", "query login($input: LoginInput!) { login(input: $input) }",
              {"input": {"email": email, "password": password}})
    # SMTP is unset so the 6-digit code is unreadable; mark verified directly.
    # LoginGuard (Workspace/index.tsx) redirects any !isEmailVerified user to
    # /verify-email based on query userDetail -> usermodels.isEmailVerified.
    # A fresh signUp always creates isEmailVerified:false, so every seed run
    # (including idempotent re-seeds that recreate the user) must set this.
    api.mongo_eval(
        'db.getSiblingDB("heyform").usermodels.updateOne({email:"%s"},'
        '{$set:{isEmailVerified:true}})' % email)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="9157")
    ap.add_argument("--email", default="tester@example.com")
    ap.add_argument("--password", default="SmokePass123!")
    ap.add_argument("--name", default="Tester")
    args = ap.parse_args()

    api = Api(f"http://127.0.0.1:{args.port}")
    ensure_user(api, args.email, args.password, args.name)

    teams = api.check(None, "query teams { teams { id name projects { id name } } }",
                      {})["teams"]
    if not teams:
        # Fresh sign-up has no workspace until the onboarding createTeam call;
        # mirror the webapp flow with the deterministic seed names directly.
        team_id = api.check(
            "createTeam", "mutation createTeam($input: CreateTeamInput!) { createTeam(input: $input) }",
            {"input": {"name": "Acme Feedback", "projectName": "Website"}})["createTeam"]
        teams = api.check(None, "query teams { teams { id name projects { id name } } }",
                          {})["teams"]
    if not teams:
        raise RuntimeError("workspace creation failed")
    team_id = teams[0]["id"]
    project_id = teams[0]["projects"][0]["id"] if teams[0].get("projects") else None
    if not project_id:
        raise RuntimeError("workspace has no project")

    # Rename workspace/project to the deterministic seed theme.
    api.check(None, "mutation updateTeam($input: UpdateTeamInput!) { updateTeam(input: $input) }",
              {"input": {"teamId": team_id, "name": "Acme Feedback"}})
    api.check(None, "mutation renameProject($input: RenameProjectInput!) { renameProject(input: $input) }",
              {"input": {"projectId": project_id, "name": "Website"}})

    # Remove prior seed forms (by stable name) for idempotency. NORMAL forms
    # must move to trash first: deleteForm only hard-deletes TRASH forms.
    existing = api.check(
        None,
        "query forms($input: FormsInput!) { forms(input: $input) { id name } }",
        {"input": {"projectId": project_id, "status": 1}})["forms"]
    trashed = api.check(
        None,
        "query forms($input: FormsInput!) { forms(input: $input) { id name } }",
        {"input": {"projectId": project_id, "status": 2}})["forms"]
    want = {f["name"] for f in SEED_FORMS}
    for f in existing:
        if f["name"] in want:
            api.check(None,
                      "mutation moveFormToTrash($input: FormDetailInput!) { moveFormToTrash(input: $input) }",
                      {"input": {"formId": f["id"]}})
            api.check(None,
                      "mutation deleteForm($input: FormDetailInput!) { deleteForm(input: $input) }",
                      {"input": {"formId": f["id"]}})
    for f in trashed:
        if f["name"] in want:
            api.check(None,
                      "mutation deleteForm($input: FormDetailInput!) { deleteForm(input: $input) }",
                      {"input": {"formId": f["id"]}})

    def create(name):
        return api.check(
            "createForm", "mutation createForm($input: CreateFormInput!) { createForm(input: $input) }",
            {"input": {"projectId": project_id, "name": name,
                       "interactiveMode": 1, "kind": 1}})["createForm"]

    def publish(fid, drafts):
        return api.check(
            "publishForm",
            "mutation publishForm($input: UpdateFormSchemasInput!) { publishForm(input: $input) }",
            {"input": {"formId": fid, "version": 0, "drafts": drafts}})["publishForm"]

    form_ids = {}
    form_ids["csat"] = create("Customer Satisfaction Survey")
    publish(form_ids["csat"], CSAT_DRAFTS)
    # German locale so the public share page renders German chrome.
    # updateForm maps locale -> settings.locale; publishForm only $sets
    # fields/active, so the locale survives publish and reseed rebuilds it.
    api.check("updateForm",
              "mutation updateForm($input: UpdateFormInput!) { updateForm(input: $input) }",
              {"input": {"formId": form_ids["csat"], "locale": "de"}})
    form_ids["contact"] = create("Contact Us")
    publish(form_ids["contact"], CONTACT_DRAFTS)
    form_ids["workshop"] = create("Workshop Interests")
    publish(form_ids["workshop"], WORKSHOP_DRAFTS)
    form_ids["feedback"] = create("Product Feedback Scale")
    publish(form_ids["feedback"], FEEDBACK_DRAFTS)
    form_ids["rsvp"] = create("Product Launch RSVP")
    api.check("updateFormSchemas",
              "mutation updateFormSchemas($input: UpdateFormSchemasInput!) { updateFormSchemas(input: $input) { version } }",
              {"input": {"formId": form_ids["rsvp"], "version": 0, "drafts": RSVP_DRAFTS}})
    form_ids["news"] = create("Old Newsletter Signup")
    publish(form_ids["news"], NEWS_DRAFTS)
    api.check(None,
              "mutation moveFormToTrash($input: FormDetailInput!) { moveFormToTrash(input: $input) }",
              {"input": {"formId": form_ids["news"]}})

    # Logic + variable on the CSAT form (navigate Yes -> comment; survey_year=2026).
    api.check(None, "mutation ($input: UpdateFormLogicsInput!) { updateFormLogics(input: $input) }",
              {"input": {"formId": form_ids["csat"], "logics": CSAT_LOGIC}})
    api.check(None, "mutation ($input: UpdateFormVariablesInput!) { updateFormVariables(input: $input) }",
              {"input": {"formId": form_ids["csat"], "variables": CSAT_VARIABLES}})

    # Public submissions through openForm -> completeSubmission (drives analytics).
    anon = Api(f"http://127.0.0.1:{args.port}", device="seed-public")
    sub_count = 0
    for fid, answer_sets in ((form_ids["csat"], CSAT_SUBMISSIONS),
                             (form_ids["contact"], CONTACT_SUBMISSIONS),
                             (form_ids["feedback"], FEEDBACK_SUBMISSIONS)):
        for i, answers in enumerate(answer_sets):
            token = anon.check(
                None, "query openForm($input: OpenFormInput!) { openForm(input: $input) }",
                {"input": {"formId": fid}}, anon=f"seed-anon-{fid}-{i}")["openForm"]
            anon.check(
                "completeSubmission",
                "mutation completeSubmission($input: CompleteSubmissionInput!) { completeSubmission(input: $input) { clientSecret } }",
                {"input": {"formId": fid, "answers": answers,
                           "hiddenFields": [], "openToken": token}},
                anon=f"seed-anon-{fid}-{i}")
            sub_count += 1

    # Star the first CSAT submission so category filters have visible state.
    subs = api.check(
        None,
        "query submissions($input: SubmissionsInput!) { submissions(input: $input) { total submissions { id } } }",
        {"input": {"formId": form_ids["csat"]}})["submissions"]
    starred = 0
    if subs["submissions"]:
        api.check(None,
                  "mutation updateSubmissionsCategory($input: UpdateSubmissionsCategoryInput!) { updateSubmissionsCategory(input: $input) }",
                  {"input": {"formId": form_ids["csat"],
                             "submissionIds": [subs["submissions"][0]["id"]],
                             "category": "starred"}})
        starred = 1

    # Rebuild the async report snapshot deterministically. FormReportQueue is
    # rate-limited (FORM_REPORT_RATE) so the worker snapshot after the first
    # submission is stale once the second lands. Recompute with the service's
    # own rule: per-field count/total over PUBLIC submissions, numeric average
    # for rating/opinion_scale, per-choice counts for select fields.
    report_js = (
        'var dbx=db.getSiblingDB("heyform");'
        'var form=dbx.formmodels.findOne({_id:"%s"});' % form_ids["csat"] +
        'var subs=dbx.submissionmodels.find({formId:"%s",status:1}).toArray();' % form_ids["csat"] +
        'var responses=[];'
        'var flat=function(fs){var o=[];fs.forEach(function(f){o.push(f)});return o;};'
        'flat(form.fields).forEach(function(f){'
        'var ans=subs.map(function(s){return s.answers.filter(function(a){return a.id===f.id})[0]}).filter(Boolean);'
        'if(ans.length<1){return;}'
        'var r={id:f.id,total:subs.length,count:ans.length,average:0,chooses:[]};'
        'ans.forEach(function(a){if(a.value===null||a.value===undefined){return;}'
        'if(f.kind==="opinion_scale"||f.kind==="rating"){var v=Number(a.value);r.average+=v;r.chooses[v]=(r.chooses[v]||0)+1;}'
        'else if(f.kind==="yes_no"||f.kind==="multiple_choice"||f.kind==="picture_choice"){'
        'var vals=(f.kind==="yes_no")?[a.value]:(a.value.value||[]);'
        '(f.properties.choices||[]).forEach(function(c){var n=vals.indexOf(c.id)>=0?1:0;'
        'var p=r.chooses.filter(function(x){return x&&x.id===c.id})[0];'
        'if(p){p.count+=n}else{r.chooses.push({id:c.id,count:n})}})}});'
        'r.average=parseFloat((r.average/r.count).toFixed(1));if(isNaN(r.average)){r.average=0}'
        'responses.push(r)});'
        'dbx.formreportmodels.deleteMany({formId:"%s"});' % form_ids["csat"] +
        'dbx.formreportmodels.insert({formId:"%s",responses:responses});' % form_ids["csat"] +
        'print("report rebuilt:"+responses.length)'
    )
    print("    " + api.mongo_eval(report_js))

    print(json.dumps({
        "email": args.email, "workspace": "Acme Feedback", "project": "Website",
        "forms": SEED_FORMS, "form_ids": form_ids,
        "submissions_created": sub_count, "submissions_starred": starred,
    }))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 - seed must fail loudly with one message
        print(f"seed failed: {e}", file=sys.stderr)
        sys.exit(1)
