# Repository development and release policy

- Complete changes and regression tests locally before publishing. Keep each version in one Chinese commit, using the existing format: vX.Y.Z 中文变更摘要.
- Publish one version tag and one GitHub Release for each completed version. All newly published releases must be normal stable releases: neither Draft nor Pre-release. Do not publish an unverified build as a substitute for testing.
- Keep version numbers, lockfile, pinned bootstrap command and bilingual README/install guides synchronized. Do not move previously published tags without explicit owner approval.
- Keep README concise; place version-specific change notes in Releases.
- For web updates, keep installer/host privileges outside the web process, validate stable tags and retain backup/recovery controls.
