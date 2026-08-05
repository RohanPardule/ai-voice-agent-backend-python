"""Quick Mongo connectivity check / catalog peek (local debugging)."""

from database.catalog import list_experiences, list_properties, list_rooms
from database.mongo import get_db, mongo_ready

if __name__ == "__main__":
    print("mongo_ready:", mongo_ready())
    db = get_db()
    print("db:", db.name)
    print("collections:", sorted(db.list_collection_names()))
    print("\nProperties:")
    for p in list_properties(limit=4):
        print("-", p.get("property_name"), "|", p.get("city"))
    print("\nRooms sample:")
    for r in list_rooms(limit=5):
        print("-", r.get("property_name"), "→", r.get("room_name"))
    print("\nExperiences sample:")
    for e in list_experiences(limit=5):
        print("-", e.get("property_name"), "→", e.get("experience_name"))
