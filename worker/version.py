"""The only program dispatched to the read-only release worker."""
def release_label():
    return "SCIAuto P2.1"


print(release_label(), flush=True)
