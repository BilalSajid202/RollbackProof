# DeployProof

Can the previous release keep serving requests after this migration, and can the team roll back after new writes?

DeployProof answers that for Django releases. It runs both releases against the old and the upgraded schema in an isolated local
database and reports which combination fails. It works offline and has no runtime dependencies. Only exit 0 means the requested
operation passed.

See the [specification](DeployProof-SRS.md) and the [implementation plan](docs/PLAN.md).
