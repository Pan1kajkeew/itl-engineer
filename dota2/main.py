from .collector import SnapshotCollector


def main():
    snapshot, path = SnapshotCollector().build()
    print(f"Snapshot saved: {path}")
    print(f"Series: {len(snapshot['series'])}")
    print(f"Maps: {len(snapshot['maps'])}")
    print(f"Live target games: {len(snapshot['live_games'])}")
    print("Decision: NO_PICK")
    print("Bookmaker data used: False")


if __name__ == "__main__":
    main()
