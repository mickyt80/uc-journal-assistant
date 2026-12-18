# Putting the project on GitHub

What to do after `git init` and the first commit, and why `git push origin main` failed with:

```
error: src refspec main does not match any
error: failed to push some refs to 'origin'
```

## Why it failed

1. **The branch is called `master`, not `main`.** Older git versions name the first branch
   `master`, so there is no `main` to push.
2. **There is no remote called `origin`.** The repository isn't connected to GitHub yet.

The first commit itself is fine: it has no `.env`, databases, guidance store, checkpoints or
`node_modules`. Three hidden files were left out of it (`git add *` skips names starting with a
dot): `.gitignore`, `.dockerignore` and `.github/` (the CI workflow).

## The fix

Run these in the project folder:

```bash
# 1. Commit the hidden files that were left out
git add .gitignore .dockerignore .github
git commit -m "Add ignore files and CI workflow"

# 2. Rename the branch to main
git branch -M main

# 3. Create an EMPTY repository on GitHub (no README, no .gitignore, no licence),
#    then connect it
git remote add origin https://github.com/<your-user>/uc-journal-assistant.git

# 4. Push, and remember origin/main for later pushes
git push -u origin main
```

After step 4, later pushes are just `git push`.

To keep `master` instead, skip step 2 and push with `git push -u origin master`. CI runs on any
branch, but the full evaluation only runs on pushes to `main` (see below).

If step 3 says `remote origin already exists`, check it with `git remote -v`, then fix it with
`git remote set-url origin <url>`.

If the push asks for a password, GitHub needs a personal access token instead (GitHub → Settings →
Developer settings → Personal access tokens), or set up an SSH key and use the
`git@github.com:<your-user>/uc-journal-assistant.git` address.

## Before every commit

```bash
git status
```

Check that none of these are listed: `.env` (the API key), `data/ucj.db`, `rag/chroma_store/`,
`orchestrator/checkpoints.sqlite`, `.venv/`, `node_modules/`. All are in `.gitignore`.

Use `git add .` (which includes hidden files and follows `.gitignore`) rather than `git add *`.

## Unstaging files

| Situation | Command |
|---|---|
| Before the first commit | `git rm -r --cached <path>` (the files stay on disk) |
| After the first commit | `git restore --staged <path>`, or `git restore --staged .` for everything |
| Something committed that should be ignored | add it to `.gitignore`, then `git rm -r --cached <path>` and commit |

## CI and the API key: costs money

`.github/workflows/ci.yml` runs three jobs. The two evaluation jobs call the model and are paid
for with the API key, once it is added as a repository secret:

| Job | When | Cost |
|---|---|---|
| `checks` (tests) | every push and pull request | free (no API key) |
| `eval-small` (18 cases + retrieval) | every push and same-repo pull request | about $4 a run |
| `eval-full` (every case 3 times + guidance scores) | push to `main`, **every night at 02:30**, or by hand | about $47 a run |

So with the secret in place, the nightly run alone is about $47 a day, plus $4 for every push and
$47 more for every push to `main`.

- **Without the secret,** only the free tests run; the evaluation jobs fail, as they have no key.
- **To add it:** GitHub → the repository → Settings → Secrets and variables → Actions → New
  repository secret, named `ANTHROPIC_API_KEY`. Never commit the key itself.
- **To stop the nightly run,** delete the `schedule:` lines in `ci.yml`. The full evaluation can
  still be started by hand from the Actions tab ("Run workflow").
- **To stop paid runs on every push,** limit `eval-small` to pull requests or to manual runs.
