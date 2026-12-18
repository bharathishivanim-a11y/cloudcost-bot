from dataclasses import dataclass, field
from datetime import date

HOURS_PER_MONTH = 730


@dataclass
class Instance:
    id: str
    name: str
    type: str
    state: str              # running | stopped
    hourly_price: float
    avg_cpu_14d: float      # percent
    avg_network_mb_14d: float
    region: str = "us-east-1"


@dataclass
class Volume:
    id: str
    size_gb: int
    type: str               # gp2 | gp3 | io1 ...
    state: str              # available (unattached) | in-use
    price_per_gb: float
    days_unattached: int = 0
    region: str = "us-east-1"


@dataclass
class Address:
    allocation_id: str
    public_ip: str
    associated: bool
    monthly_price: float = 3.65
    region: str = "us-east-1"


@dataclass
class Snapshot:
    id: str
    volume_id: str
    size_gb: int
    age_days: int
    tier: str = "standard"  # standard | archive
    used_by_image: bool = False
    region: str = "us-east-1"


@dataclass
class CostLine:
    day: date
    service: str
    amount: float


@dataclass
class Alarm:
    name: str
    resource: str
    metric: str
    threshold: str
    value: str
    started_at: str
    description: str = ""


@dataclass
class Change:
    at: str
    who: str
    what: str


@dataclass
class Finding:
    """One way to save money. `kind` decides what the safe fix does."""
    id: str                 # stable: kind + resource id
    kind: str               # idle_instance | unattached_volume | unused_ip | old_snapshot
    resource_id: str
    title: str
    detail: str
    monthly_cost: float     # what it costs today
    monthly_saving: float   # what the fix saves
    fix: str                # plain words: what Approve will do
    backup: str             # plain words: what backup is taken first
    region: str = "us-east-1"
    extra: dict = field(default_factory=dict)

    @property
    def resource_type(self) -> str:
        return {"idle_instance": "EC2 server", "unattached_volume": "EBS disk",
                "unused_ip": "Elastic IP address", "old_snapshot": "EBS snapshot"}.get(self.kind, self.kind)

    @property
    def console_url(self) -> str:
        """Link straight to this resource in the AWS console."""
        r = self.region
        page = {"idle_instance": f"InstanceDetails:instanceId={self.resource_id}",
                "unattached_volume": f"VolumeDetails:volumeId={self.resource_id}",
                "unused_ip": f"ElasticIpDetails:AllocationId={self.resource_id}",
                "old_snapshot": f"SnapshotDetails:snapshotId={self.resource_id}"}.get(self.kind, "Home:")
        return f"https://{r}.console.aws.amazon.com/ec2/home?region={r}#{page}"
