from retrieval import collection

finding_ranges = {
    "PortSweep": ("EC2", 454, 467),
    "WinRMBruteForce": ("EC2", 486, 502),
    "Portscan": ("EC2", 569, 583),
    "RDPBruteForce": ("EC2", 811, 823),
    "SSHBruteForce": ("EC2", 848, 864),
    "DefenseEvasion:IAMUser/AnomalousBehavior": ("IAM", 94, 122)
}

data = collection.get(include=["metadatas"])

counts = {name: 0 for name in finding_ranges}
updated = []

for metadata in data["metadatas"]:
    for name, (service, start, end) in finding_ranges.items():
        matched = (
            metadata["service"] == service
            and metadata["start_line"] <= end
            and metadata["end_line"] >= start
        )

        metadata["ft_" + name] = matched

        if matched:
            counts[name] += 1

    updated.append(metadata)

collection.update(
    ids=data["ids"],
    metadatas=updated
)

for name, count in counts.items():
    print(name, ":", count)

print("Updated chunks:", len(updated))
