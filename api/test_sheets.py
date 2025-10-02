from sheets_client import append_assignment, list_assignments

append_assignment("test_user", "Math", "Homework 1", "2025-09-30T21:00:00")

rows = list_assignments()
print(rows)
