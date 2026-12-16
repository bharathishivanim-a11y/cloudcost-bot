from .base import CloudProvider
from .sample import SampleProvider


def get_provider(name: str = "sample") -> CloudProvider:
    """Pick the cloud backend. 'sample' needs no account; 'aws' is the real one."""
    if name == "aws":
        from .aws import AwsProvider
        return AwsProvider()
    return SampleProvider()
