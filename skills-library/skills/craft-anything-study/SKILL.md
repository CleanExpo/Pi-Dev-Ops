---
name: craft-anything-study
description: Runs Craft Anything (storytold/craft-anything, the craft-anything-cli binary) headless to study public reference websites or apps, then turns the captures into pattern notes we can design from. Use when asked to "study these sites", "reference study", "see how competitors lay out their pages", or to run Craft Anything in study or understand mode without the desktop app; covers the consent setup that works headless, what to keep, and what never to copy or commit.
---

# craft-anything-study

Study a reference, keep the pattern, leave the look. Craft Anything opens a site in a real
browser, captures it at several widths and reads its layout. We use that to learn how good
products structure pages, pricing and calls to action, then design our own. We never take a
site's wording, images, logos, colours or styling values, and never ship its assets.

For general investigation of shipped software (binaries, apps, bundles), the tool installs
its own `craft-anything` skill on each machine (`craft-anything-cli setup`, untracked here);
use that. This skill covers one job: a headless study run that ends in notes.

## 1. Check the install

```bash
craft-anything-cli --version     # 0.7.0 was the version this recipe ran on
craft-anything-cli doctor        # install, coding agents and engines
craft-anything-cli mcp --help    # confirm the flags below exist in your version
```

The binary is `craft-anything-cli`, built from a checkout with
`cargo install --path apps/craft-anything-cli` (source used: `~/Developer/craft-anything`).
Read that repo's README for current command names before relying on any here.

**Done when:** `doctor` passes and `mcp --help` lists `--clean-room` and `--project`.

## 2. Consent: approve one tool for one project, never everything

Opening a website runs the site's scripts, so Craft Anything asks first and refuses with
`consent_required` when nobody is in the app. On 02/12/2026, `craft-anything-cli chat --deep
--project <dir>.cany ...` stopped there: approval typed in chat does not count, and
`core_action_approve` is a permission check for coding-agent actions, not site consent. The
agent correctly stopped instead of fetching the site another way. Do not work around this.

The supported path is the refusal's own remedy, "allow it for this project": each project
folder's `project.toml` has an `allowed_tools` list. The person running the study, before the
run, approves exactly one tool for one throwaway project:

```toml
allowed_tools = ["web_site_open"]
```

Create the project with any command that names it (`craft-anything-cli --project
<study-dir>/study.cany core-session-show`), then set that line. Tested 03/12/2026:
`web_site_open` then succeeds in that project only, with no other tool approved.

Do not use `--allow-run` for a study. It approves every run-code and device tool on the
server at once; an independent review of this skill's first draft rejected that as a security
exposure (UNI-3717), and the narrow route above makes it unnecessary.

## 3. Run the study

Make a fresh study folder per run, with an empty `captures/` folder inside it
(`web_site_capture` refuses with `bad_input` when the parent folder is missing).

`mcp.json`, one server in clean room on the throwaway project:

```json
{
  "mcpServers": {
    "craft-anything": {
      "command": "<absolute path to craft-anything-cli>",
      "args": ["mcp", "--all-tools", "--clean-room", "--project", "<study-dir>/study.cany"]
    }
  }
}
```

`prompt.md`: for each site, `web_site_open` the URL, `web_site_capture` into
`<study-dir>/captures/<short-name>` at widths `[1440, 390]`, then `web_site_close`. The
capture result carries the layout outline, fonts, colours and sizes. Then write
`<study-dir>/reference-study.md` with one section per site (navigation, section order and the
job of each section, how pricing is shown, calls to action and funnel steps, advertised
features), ending with "Patterns worth adopting" and "Patterns to avoid". Tell it to describe
patterns only, never copy wording, images, logos or styling values, to record any refused
call with its error code and move on, and to cite the capture folder for each claim.

Run it on the Claude Max login, with only those three tools and writes to the study folder:

```bash
env -u ANTHROPIC_API_KEY timeout 2400 claude -p "<contents of prompt.md>" --mcp-config <study-dir>/mcp.json --strict-mcp-config --allowedTools "mcp__craft-anything__web_site_open" "mcp__craft-anything__web_site_capture" "mcp__craft-anything__web_site_close" "Edit(<study-dir>/**)" --output-format text > <study-dir>/run.log 2>&1
```

- `--strict-mcp-config` offers only this server, whatever is in the user's MCP list, so the
  user-scope `craft-anything` server stays parked (`mcp-toggle off craft-anything`). MCP
  servers are off by default and this run does not need one on.
- Name each tool in `--allowedTools`; never a `mcp__craft-anything__*` wildcard. Use `Edit(...)`
  for the file rule: Claude Code warns that `Write(...)` rules are not matched.
- Clean room reads only what a visitor sees. `web_page_show` (a DOM read) is not offered in
  clean room; the capture is enough for page patterns. Tested 03/12/2026 on one public page:
  open, capture at both widths and close all succeeded, and the capture folder held
  screenshots, `capture.json` and `README.md`. The six-site study of 02/12 ran on an earlier,
  broader recipe (Deep mode); its findings in step 4 still apply.

**Done when:** `run.log` ends with the agent's summary, `reference-study.md` exists, every
site has a capture folder or is named as failed, and no refused call was worked around.

## 4. Read the output critically

From the 02/12 run (six sites): two did not serve the given address (one redirected to
another domain, one to a sale landing page with no full menu), each page was captured as it
first loaded (drop-downs, other tabs and closed FAQ answers were not read), and phone-width
screenshots stopped partway down for four sites. Record these gaps in the notes. Statistics
and testimonials on the sites are their own claims; mark them unchecked.

## 5. Turn it into pattern notes

- Keep: structure (section order and the job of each section), funnel steps, how pricing is
  framed, what the client portal is promised to do. Write each as a pattern in our words.
- Sort each pattern into adopt or avoid against the Nexus doctrine (wiki
  `nexus-doctrine.md`): 4.7 one unverifiable claim fails client copy, 4.12 advertise only
  what has shipped. Unsourced counters, first-name-only testimonials, mock dashboards with
  invented numbers and "coming soon" features go under avoid.
- Put the notes in the project's docs (for example `apps/web/docs/nexus-reference-study.md`
  in Unite-Group), with the capture date and the site list.

**Done when:** the notes file is in the project repo, every pattern is in our own words, and
the gaps from step 4 are listed.

## 6. What never leaves the study folder

The capture folders hold `screenshot-*.png`, `capture.json` and (in Deep mode) `page.html`, and the
`.cany` project holds evidence and a journal. These are working material only: never commit
them, never copy them into `public/` or any asset folder, and never use a captured image or
string in a design. Delete the study folder when the notes are written, and park the MCP
server again if you turned it on.

**Done when:** `git status` in the project shows only the notes file, and `mcp-toggle list`
shows `craft-anything` parked.
