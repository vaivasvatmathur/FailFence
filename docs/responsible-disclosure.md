# If you find something in someone else's software

## Before you test

- Run your own copy, locally. Don't point FailFence at someone's live service unless they've agreed
  to it in writing.
- Pin the exact version and image digest so others can repeat the test.
- Write down what should happen, and where you read that, before you run anything.

## Is it really a vulnerability?

Check that all trials agree, that you set the product up the way its docs say, and that nobody has
documented or reported it yet. Look in the docs, source comments, issues and advisories.

| What you found | What to do |
|---|---|
| It's documented, or a setting someone chose | Fine to publish, but say that it's documented |
| Not documented, and it leaks data or weakens security | Report it privately first |
| Not documented, only affects availability | Report privately if an attacker could trigger it. Otherwise a public issue is fine |
| Inconclusive | Don't report it. Fix the test |
| Not sure | Treat it as undocumented |

## Reporting it

1. Follow the project's `SECURITY.md`. If there isn't one, use GitHub's private reporting, or ask the
   maintainers for a private contact without giving details away.
2. Send the version, the scenario file, the command to reproduce it, the evidence and the impact.
   Read the report before you send it, because it contains responses and tokens from the test.
3. Agree on a date to go public. 90 days is common, or sooner if there's a fix.
4. Until then, keep it out of public repos, including branches and commit messages. Deleting it later
   doesn't take it back.

## What came up so far

| Product | What happens | Status |
|---|---|---|
| Kong 3.9.5 | The rate limit fails open by default | Documented (`fault_tolerant`), nothing to report |
| APISIX 3.21.0 | Fails open with `allow_degradation` | Documented, nothing to report |
| Authorizer 2.5.4 | Rate limit and lockouts stop working when Redis refuses connections | Deliberate, going by the source comments and the `--rate-limit-fail-closed` flag |
| Authorizer 2.5.4 | Requests hang when Redis goes silent | Reported privately to the maintainers on 30 December 2026, waiting for a reply. It affects availability and needs a network failure. It was published here before this page existed |
