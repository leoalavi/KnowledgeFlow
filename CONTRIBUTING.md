# Contributing

```bash
make setup   # dependencies, .env and Git hooks
make check   # everything CI checks, except the dependency audit
make audit   # known vulnerabilities in locked dependencies
```

- Keep boto3 inside `adapters/`, `local/` and the poller. Core logic uses the interfaces in `ports.py`.
- Every state change must be a conditional write with a test for the losing side.
- Changing the result document: additions are compatible, but removals and changed meanings need a new major version. Run `make contracts` and review the difference.
- Never log document text, filenames, presigned URLs or keys.
- Test documents must be synthetic or in the public domain.
- Record decisions that are expensive to reverse in `docs/adr`.
- Update `DEVELOPMENT_STATUS.md` with real results only.
