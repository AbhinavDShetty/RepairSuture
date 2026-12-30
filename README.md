# Agentic CI Repair

When your Python project's CI fails, this GitHub Action works out why, fixes the code, **proves the fix by
rerunning the failing command**, and opens a pull request for you to review. It never pushes to your branches
and never merges.

There is no server to host: it runs inside GitHub Actions with your own LLM key.

Originally built for HackToFuture 4.0.

## Quick start

1. **Add your LLM key.** In your repository, go to Settings > Secrets and variables > Actions and add a secret
   named `LLM_API_KEY`. The default provider is [Ollama cloud](https://ollama.com); see [Settings](#settings)
   for others.
2. **Let Actions open pull requests.** Under Settings > Actions > General > Workflow permissions, tick
   "Allow GitHub Actions to create and approve pull requests".
3. **Add a repair job** after your tests ([full example](examples/ci.yml)):

```yaml
  repair:
    needs: test
    if: failure()
    uses: AbhinavDShetty/hacktofuture4-D05/.github/workflows/repair.yml@v1
    permissions:
      contents: write
      pull-requests: write
    with:
      install-command: pip install -r requirements.txt
      test-command: pytest -q
    secrets:
      llm-api-key: ${{ secrets.LLM_API_KEY }}
```

By default, checks on the new pull request wait until someone clicks **Approve workflows to run**. That is
GitHub's rule for pull requests made with the built-in token. To avoid it, pass a fine-grained token with
contents and pull-request write access as the `pr-token` secret.

## How it works

```
tests fail
   |
   v
fix job (read-only token)
   1. Rerun your commands to reproduce the failure
   2. Detective agent: finds the root cause
   3. Developer agent: proposes edits, given the logs and relevant source files
   4. Apply the edits and rerun your commands; if they still fail, undo and retry (3 attempts)
   5. Reviewer agent: gives an advisory risk opinion
   |
   v  verified fix only
publish job (write token, never runs repository code)
   6. Checks the edits again and opens a pull request
   |
   v
you review and merge, or close it
```

If no proposal passes, nothing is opened and the run summary says so.

## Settings

| Input | Default | Meaning |
|---|---|---|
| `test-command` | required | The command that fails in CI |
| `install-command` | none | Runs first; failures here (such as a bad dependency) are repaired too |
| `python-version` | `3.12` | Python used to run your commands |
| `llm-base-url` | `https://ollama.com/v1` | Any endpoint with an OpenAI-compatible `/chat/completions` |
| `llm-model` | `gpt-oss:120b` | Model name at that endpoint |
| `attempts` | `3` | Maximum fixes to try |
| `timeout` | `900` | Seconds allowed for each run of your commands |
| `allow-test-edits` | `false` | Let fixes change test files |
| `dashboard-url` | none | Optional [dashboard](#optional-dashboard) |

Secrets: `llm-api-key` (required), `pr-token` and `dashboard-secret` (optional).

## Safety

- **Your code goes to the LLM provider.** Failure logs, the latest diff and relevant source files are sent to the
  endpoint you choose. Files that look like secrets (`.env`, `*.pem` and similar) are left out.
- **Fixes can't touch** CI configuration, or test files unless you allow it. Every edit must match exactly;
  one bad edit rejects the whole proposal.
- **No loops, no forks.** Repair branches are never repaired, and pull requests from forks are skipped.
- **AI-generated code runs only in the job with a read-only token.** The LLM key is removed from the environment
  of your commands, but it is on the same machine, so use a key with a spending limit.
- **Passing tests don't prove a fix is right.** Review the pull request as you would any other.

## Run it locally

Needs Python 3.10+ and git, with nothing to install. It edits the checkout in place, so commit your work first.

```bash
export AGENTIC_LLM_API_KEY=...
python repair.py fix "pytest -q" --repo path/to/project
```

For a local Ollama server, add `--base-url http://localhost:11434/v1 --model <model>`.

## Optional dashboard

A read-only page listing repairs across your repositories. It holds no GitHub or LLM credentials.

```bash
docker build -t agentic-dashboard dashboard
docker run -d -p 127.0.0.1:8000:8000 -v agentic-data:/data \
  -e DASHBOARD_PASSWORD=<12+ characters> -e DASHBOARD_SECRET=<32+ random characters> agentic-dashboard
```

Put it behind an HTTPS reverse proxy, then set `dashboard-url` and pass the same secret as `dashboard-secret`.
Log in with any username and the password.

## Development

```bash
pip install -r dashboard/requirements.txt -r tests/requirements.txt
pytest -q
AGENTIC_LLM_API_KEY=... python evals/run.py    # fix rate of a real model on small broken projects
```

| Path | Contents |
|---|---|
| `agentic_repair/` | The engine (standard library only) |
| `repair.py` | Command-line entry point |
| `actions/` | The `fix` and `publish` actions |
| `.github/workflows/repair.yml` | The reusable workflow that users call |
| `dashboard/` | The optional dashboard |
| `evals/`, `tests/` | Model evaluation and automated tests |

**Releasing:** `repair.yml` loads its actions from the `v1` tag, so move that tag to each compatible release.
