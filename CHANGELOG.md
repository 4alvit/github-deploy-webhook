# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.1] - Unreleased

### Changed

- ci: render the toolkit pin at 4b3bddac (#107)
- ci: render the toolkit pin at 1848c1ca (#106)
- ci: render the toolkit pin at d31a7e02 (#105)
- ci: render the toolkit pin at d2117b0e (#104)
- docs: update archived-template active toolkit pin (#101)
- ci: render the toolkit pin at 20b6abe6 (#100)
- ci: render the toolkit pin at 7bfbe9d9 (#99)
- ci: render the toolkit pin at 909a3f8a (#98)

### Upgrade

TODO(release-owner)

### Security

TODO(release-owner)

## [0.1.0]

First versioned release of the deploy webhook. The service that receives
authenticated GitHub and GitLab events and dispatches deployments for Victron
devices, Portainer stacks and k3s workloads is published as a reviewed source
archive under the estate's nightly, beta, RC and stable channels.

### Upgrade

Install the archive on the host that terminates the webhook, keep the existing
`WEBHOOK_SECRET` and provider tokens in the platform's secret store, and restart
the service with the Compose file in `compose/`. The dispatch paths, event
filters and Terraform inputs are unchanged from the revision this release was
cut at, so no configuration migration is required.

### Security

Published only from a signed release run whose artifacts are checksummed and
retained. No credentials, tunnel tokens or device secrets are part of the
archive; the Terraform variables file ships as `terraform.tfvars.example`.
