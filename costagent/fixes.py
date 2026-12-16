"""Step 5: safe fixes. Always: backup first, then act, then log who approved it.
In dry-run mode (the default) nothing is changed, it only logs what it would do."""
from dataclasses import dataclass

from .models import Finding


@dataclass
class FixResult:
    ok: bool
    message: str
    backup_id: str | None = None


def apply_fix(cloud, store, finding: Finding, user: str, dry_run: bool = True) -> FixResult:
    d = store.decision(finding.id)
    if d and d["status"] in ("fixed", "approved"):
        return FixResult(False, f"Already handled by <@{d['by_user']}>.")

    # Claim it first so two people clicking Approve at once can't run it twice.
    store.set_decision(finding.id, "approved", user)
    store.log(user, "approved", finding.id, finding.resource_id, saving=finding.monthly_saving, dry_run=dry_run)

    if dry_run:
        store.set_decision(finding.id, "fixed", user)
        store.log(user, "dry_run", finding.id, finding.resource_id, would=finding.fix, backup=finding.backup)
        return FixResult(True, f"Dry run: would {finding.backup.lower()} then {finding.fix.lower()} Nothing was changed.")

    try:
        backup_id = None
        if finding.kind == "idle_instance":
            backup_id = cloud.backup_instance(finding.resource_id)
            store.log(user, "backup", finding.id, finding.resource_id, backup_id=backup_id)
            cloud.stop_instance(finding.resource_id)
        elif finding.kind == "unattached_volume":
            backup_id = cloud.backup_volume(finding.resource_id)
            store.log(user, "backup", finding.id, finding.resource_id, backup_id=backup_id)
            cloud.delete_volume(finding.resource_id)
        elif finding.kind == "unused_ip":
            store.log(user, "backup", finding.id, finding.resource_id, recorded_ip=finding.extra.get("public_ip"))
            cloud.release_address(finding.resource_id)
        elif finding.kind == "old_snapshot":
            cloud.archive_snapshot(finding.resource_id)
        else:
            raise ValueError(f"Unknown finding kind {finding.kind}")
    except Exception as e:
        store.set_decision(finding.id, "failed", user)
        store.log(user, "failed", finding.id, finding.resource_id, error=str(e))
        return FixResult(False, f"Fix failed: {e}. Nothing else was changed.")

    store.set_decision(finding.id, "fixed", user)
    store.log(user, "fixed", finding.id, finding.resource_id, backup_id=backup_id, saving=finding.monthly_saving)
    backup_note = f" Backup: `{backup_id}`." if backup_id else ""
    return FixResult(True, f"Done. Saves about ${finding.monthly_saving:,.2f}/month.{backup_note}", backup_id)
