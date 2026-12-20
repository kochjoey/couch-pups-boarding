# Couch Pups Boarding v0.2.42

- Administrators can check for signed updates, pause daily checks, and see new versions in the notification bell.
- Updates can be downloaded from GitHub or uploaded from a signed offline package.
- Installation verifies the package before restarting. Settings shows local backups and the previous version when rollback is available.

This release introduces the package updater. Existing installations using the legacy Git tag updater need the one-time host upgrade described in [the installation guide](README.md#signed-github-updates). No database migration is required from v0.2.41.
