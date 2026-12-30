# Responsible disclosure

What to do when FailFence shows a weakness in software that someone else maintains.

## Before testing

- Test only a copy that you run yourself, in FailFence's local containers. Never point it at a
  service that other people operate, unless its owner has authorised the test in writing.
- Pin the exact version and image digest, so that the maintainers can repeat the test.
- Write down the expected behaviour, and where it comes from, before measuring.

## Is it a vulnerability?

1. **Reproduced:** the verdict is a confirmed fail-open or stale grant, and all trials agree.
2. **Not caused by the setup:** the configuration follows the product's documentation.
3. **Not already known:** search the documentation, source comments, issues and advisories.

| Situation | What to do |
|---|---|
| Documented, or a setting that the operator chose | Publish as a measurement, and say that it is documented |
| Undocumented, and releases data or weakens a security control | Report privately first |
| Undocumented, and only affects availability | Report privately first if someone could trigger it; otherwise a public issue is acceptable |
| Inconclusive | Do not report it as a weakness. Improve the experiment |
| Unsure | Treat it as undocumented |

## Reporting privately

1. Follow the project's `SECURITY.md`. Without one, use GitHub's private vulnerability reporting, or
   ask the maintainers for a private contact without giving details.
2. Include the version and digest, the scenario file, the command from **Steps to reproduce**, the
   evidence for each phase, the impact, and the conditions an attacker needs. Read the report first:
   it contains response excerpts and tokens from the test containers.
3. Agree on a publication date. 90 days is a common default, or earlier once a fix is released.
4. Until then, keep the scenario, results and discussion out of public repositories, including
   branches and commit messages. Deleting them later does not undo publication.
5. Publish afterwards with the fixed version, and credit the maintainers' work.

## Record

| Product | Behaviour | Status |
|---|---|---|
| Kong 3.9.5 | Rate limit fails open by default | Documented (`fault_tolerant`); no report needed |
| APISIX 3.21.0 | Fails open with `allow_degradation` | Documented; no report needed |
| Authorizer 2.5.4 | Request limit and lockouts fail open when Redis refuses connections | Deliberate, according to source comments and the `--rate-limit-fail-closed` flag; no report needed |
| Authorizer 2.5.4 | Requests hang when Redis silently stops answering | Affects availability and needs a network failure, not an attacker's request. Not found in the documentation or issues searched so far, but that search is incomplete. Not reported yet. It was published here before this process existed |
