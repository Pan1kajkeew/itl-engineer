from .collector import SnapshotCollector


def main():
    snapshot, path = SnapshotCollector().build()
    print(f"Snapshot saved: {path}")
    print(f"Maps: {len(snapshot['map_records'])}")
    print(f"Live games: {len(snapshot['live_games'])}")
    print(f"Fixtures: {len(snapshot['series_fixtures'])}")
    print("Decision: NO_PICK")


if __name__ == "__main__":
    main()
