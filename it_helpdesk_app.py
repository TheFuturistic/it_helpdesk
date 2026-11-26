import os
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation

import mysql.connector
from mysql.connector import Error


# ---------------------------------------------------------------------
# DATABASE CONNECTION
# ---------------------------------------------------------------------

def create_connection():
    try:
        connection = mysql.connector.connect(
            host=os.getenv("DB_HOST", "localhost"),
            user=os.getenv("DB_USER", "root"),
            password=os.getenv("DB_PASSWORD", "Sherlock@200723"),
            database=os.getenv("DB_NAME", "it_helpdesk"),
            autocommit=False
        )
        if connection.is_connected():
            print("Connected to the IT Helpdesk MySQL database.")
            return connection
    except Error as exc:
        print(f"Could not connect to MySQL: {exc}")
        print("Check that MySQL is running and your DB_* environment variables are correct.")
    return None


def run_query(connection, query, params=None, fetch="none"):
    """Execute a parameterized query and optionally return rows."""
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(query, params or ())
        if fetch == "one":
            result = cursor.fetchone()
        elif fetch == "all":
            result = cursor.fetchall()
        else:
            result = None
        return result
    finally:
        cursor.close()


def print_rows(rows, empty_message="No records found."):
    if not rows:
        print(empty_message)
        return
    for row in rows:
        print("-" * 78)
        for key, value in row.items():
            print(f"{key}: {value}")
    print("-" * 78)


def ask_int(prompt, minimum=None):
    while True:
        try:
            value = int(input(prompt).strip())
            if minimum is not None and value < minimum:
                print(f"Enter a number greater than or equal to {minimum}.")
                continue
            return value
        except ValueError:
            print("Please enter a valid whole number.")


def ask_text(prompt, allow_blank=False):
    while True:
        value = input(prompt).strip()
        if value or allow_blank:
            return value
        print("This field cannot be empty.")


def actor_exists(connection, user_id):
    row = run_query(
        connection,
        "SELECT user_id FROM user_account WHERE user_id = %s AND is_active = TRUE",
        (user_id,),
        "one"
    )
    return row is not None


def get_actor_id(connection):
    while True:
        user_id = ask_int("Enter your existing user ID (audit user): ", 1)
        if actor_exists(connection, user_id):
            return user_id
        print("That active user ID was not found.")


def get_status_id(connection, status_name):
    row = run_query(
        connection,
        "SELECT status_id FROM incident_status WHERE status_name = %s",
        (status_name,),
        "one"
    )
    return row["status_id"] if row else None


def incident_exists(connection, incident_id):
    return run_query(
        connection,
        "SELECT incident_id FROM incident WHERE incident_id = %s",
        (incident_id,),
        "one"
    ) is not None


# ---------------------------------------------------------------------
# INCIDENT / TICKET MANAGEMENT
# ---------------------------------------------------------------------

def create_incident(connection):
    print("\nCREATE NEW INCIDENT")
    created_by = get_actor_id(connection)
    category_id = ask_int("Category ID: ", 1)
    priority_id = ask_int("Priority ID (1=Low, 2=Medium, 3=High, 4=Critical): ", 1)
    title = ask_text("Incident title: ")
    description = ask_text("Incident description: ")

    cursor = connection.cursor()
    try:
        # Existing stored procedure inserts the incident and its SLA tracking row.
        results = cursor.callproc(
            "sp_create_incident",
            (created_by, category_id, priority_id, title, description)
        )
        connection.commit()

        created_id = None
        for result_cursor in cursor.stored_results():
            row = result_cursor.fetchone()
            if row:
                created_id = row[0]
            result_cursor.close()

        if created_id is None:
            # Fallback: procedure output parameter/result may differ by connector version.
            row = run_query(
                connection,
                "SELECT incident_id FROM incident WHERE created_by=%s AND title=%s "
                "ORDER BY incident_id DESC LIMIT 1",
                (created_by, title),
                "one"
            )
            created_id = row["incident_id"] if row else None

        print(f"Incident created successfully. Incident ID: {created_id}")
    except Error as exc:
        connection.rollback()
        print(f"Could not create incident: {exc}")
    finally:
        cursor.close()


def view_all_incidents(connection):
    rows = run_query(
        connection,
        """
        SELECT i.incident_id, i.title, c.category_name, p.priority_name,
               s.status_name, reporter.full_name AS created_by,
               tech.full_name AS assigned_technician, i.created_at
        FROM incident i
        JOIN incident_category c ON i.category_id = c.category_id
        JOIN priority p ON i.priority_id = p.priority_id
        JOIN incident_status s ON i.status_id = s.status_id
        JOIN user_account reporter ON i.created_by = reporter.user_id
        LEFT JOIN technician t ON i.assigned_technician_id = t.user_id
        LEFT JOIN user_account tech ON t.user_id = tech.user_id
        ORDER BY i.created_at DESC
        """,
        fetch="all"
    )
    print_rows(rows)


def view_open_incidents(connection):
    rows = run_query(
        connection,
        """
        SELECT * FROM vw_open_incidents
        ORDER BY created_at DESC
        """,
        fetch="all"
    )
    print_rows(rows, "There are no open incidents.")


def view_incident_details(connection):
    incident_id = ask_int("Enter incident ID: ", 1)
    row = run_query(
        connection,
        """
        SELECT i.*, c.category_name, p.priority_name, s.status_name,
               reporter.full_name AS reporter_name,
               tech.full_name AS technician_name
        FROM incident i
        JOIN incident_category c ON i.category_id = c.category_id
        JOIN priority p ON i.priority_id = p.priority_id
        JOIN incident_status s ON i.status_id = s.status_id
        JOIN user_account reporter ON i.created_by = reporter.user_id
        LEFT JOIN technician t ON i.assigned_technician_id = t.user_id
        LEFT JOIN user_account tech ON t.user_id = tech.user_id
        WHERE i.incident_id = %s
        """,
        (incident_id,),
        "one"
    )
    if not row:
        print("Incident not found.")
        return
    print_rows([row])

    history = run_query(
        connection,
        """
        SELECT h.history_id, h.old_status_id, old_s.status_name AS old_status,
               h.new_status_id, new_s.status_name AS new_status,
               u.full_name AS changed_by, h.change_note, h.changed_at
        FROM incident_history h
        LEFT JOIN incident_status old_s ON h.old_status_id = old_s.status_id
        LEFT JOIN incident_status new_s ON h.new_status_id = new_s.status_id
        JOIN user_account u ON h.changed_by = u.user_id
        WHERE h.incident_id = %s
        ORDER BY h.changed_at, h.history_id
        """,
        (incident_id,),
        "all"
    )
    print("\nINCIDENT HISTORY")
    print_rows(history)


def update_incident_details(connection):
    incident_id = ask_int("Incident ID to update: ", 1)
    if not incident_exists(connection, incident_id):
        print("Incident not found.")
        return

    new_title = ask_text("New title: ")
    new_description = ask_text("New description: ")
    try:
        run_query(
            connection,
            "UPDATE incident SET title=%s, description=%s WHERE incident_id=%s",
            (new_title, new_description, incident_id)
        )
        connection.commit()
        print("Incident details updated.")
    except Error as exc:
        connection.rollback()
        print(f"Update failed: {exc}")


def assign_technician(connection):
    incident_id = ask_int("Incident ID: ", 1)
    technician_id = ask_int("Technician user ID: ", 1)
    changed_by = get_actor_id(connection)

    cursor = connection.cursor()
    try:
        # Stored procedure validates the technician, locks the incident row,
        # updates the assignment and creates history through the trigger.
        cursor.callproc("sp_assign_technician", (incident_id, technician_id, changed_by))
        connection.commit()
        print("Technician assigned successfully.")
    except Error as exc:
        connection.rollback()
        print(f"Assignment failed: {exc}")
    finally:
        cursor.close()


def update_incident_status(connection):
    incident_id = ask_int("Incident ID: ", 1)
    if not incident_exists(connection, incident_id):
        print("Incident not found.")
        return

    print("Available statuses:")
    statuses = run_query(
        connection,
        "SELECT status_id, status_name FROM incident_status ORDER BY status_id",
        fetch="all"
    )
    print_rows(statuses)
    status_id = ask_int("New status ID: ", 1)
    actor_id = get_actor_id(connection)

    status = run_query(
        connection,
        "SELECT status_id FROM incident_status WHERE status_id=%s",
        (status_id,),
        "one"
    )
    if not status:
        print("Invalid status ID.")
        return

    cursor = connection.cursor()
    try:
        # The trigger reads this session variable to attribute history to the actor.
        cursor.execute("SET @incident_changed_by = %s", (actor_id,))
        cursor.execute(
            "UPDATE incident SET status_id=%s WHERE incident_id=%s",
            (status_id, incident_id)
        )
        cursor.execute("SET @incident_changed_by = NULL")
        connection.commit()
        print("Incident status updated. Status history is recorded automatically.")
    except Error as exc:
        connection.rollback()
        try:
            cursor.execute("SET @incident_changed_by = NULL")
        except Error:
            pass
        print(f"Status update failed: {exc}")
    finally:
        cursor.close()


# ---------------------------------------------------------------------
# RESOLUTION, ESCALATION, FEEDBACK
# ---------------------------------------------------------------------

def record_resolution(connection):
    incident_id = ask_int("Incident ID to resolve: ", 1)
    if not incident_exists(connection, incident_id):
        print("Incident not found.")
        return

    technician_id = ask_int("Resolving technician user ID: ", 1)
    details = ask_text("Resolution details: ")

    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO resolution
                (incident_id, resolved_by, resolution_details)
            VALUES (%s, %s, %s)
            """,
            (incident_id, technician_id, details)
        )
        # trg_resolution_updates_status automatically sets status to Resolved.
        connection.commit()
        print("Resolution recorded. The database trigger updates the incident status.")
    except Error as exc:
        connection.rollback()
        print(f"Could not record resolution: {exc}")
    finally:
        cursor.close()


def escalate_incident(connection):
    incident_id = ask_int("Incident ID to escalate: ", 1)
    if not incident_exists(connection, incident_id):
        print("Incident not found.")
        return
    escalated_by = get_actor_id(connection)
    level = ask_int("Escalation level (1 or higher): ", 1)
    reason = ask_text("Reason for escalation: ")

    try:
        run_query(
            connection,
            """
            INSERT INTO escalation
                (incident_id, escalated_by, escalation_level, reason)
            VALUES (%s, %s, %s, %s)
            """,
            (incident_id, escalated_by, level, reason)
        )
        connection.commit()
        print("Incident escalated successfully.")
    except Error as exc:
        connection.rollback()
        print(f"Escalation failed: {exc}")


def submit_feedback(connection):
    incident_id = ask_int("Incident ID: ", 1)
    if not incident_exists(connection, incident_id):
        print("Incident not found.")
        return
    submitted_by = get_actor_id(connection)
    rating = ask_int("Rating (1-5): ", 1)
    if rating > 5:
        print("Rating must be between 1 and 5.")
        return
    comments = ask_text("Comments (optional): ", allow_blank=True)

    try:
        run_query(
            connection,
            """
            INSERT INTO feedback (incident_id, submitted_by, rating, comments)
            VALUES (%s, %s, %s, %s)
            """,
            (incident_id, submitted_by, rating, comments or None)
        )
        connection.commit()
        print("Feedback submitted successfully.")
    except Error as exc:
        connection.rollback()
        print(f"Feedback could not be submitted: {exc}")


# ---------------------------------------------------------------------
# ASSET MANAGEMENT
# ---------------------------------------------------------------------

def view_assets(connection):
    rows = run_query(
        connection,
        """
        SELECT a.asset_id, a.asset_tag, a.asset_name, a.asset_type,
               a.serial_number, d.department_name, a.purchase_date, a.asset_status
        FROM asset a
        LEFT JOIN department d ON a.department_id = d.department_id
        ORDER BY a.asset_id
        """,
        fetch="all"
    )
    print_rows(rows)


def add_asset(connection):
    print("\nADD ASSET")
    asset_tag = ask_text("Asset tag: ")
    asset_name = ask_text("Asset name: ")
    asset_type = ask_text("Asset type: ")
    serial_number = ask_text("Serial number (leave blank if unavailable): ", True)
    department_id_text = input("Department ID (leave blank if none): ").strip()
    department_id = int(department_id_text) if department_id_text else None
    purchase_date = ask_text("Purchase date YYYY-MM-DD (leave blank if unknown): ", True)

    try:
        run_query(
            connection,
            """
            INSERT INTO asset
                (asset_tag, asset_name, asset_type, serial_number,
                 department_id, purchase_date)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (asset_tag, asset_name, asset_type, serial_number or None,
             department_id, purchase_date or None)
        )
        connection.commit()
        print("Asset added successfully.")
    except (Error, ValueError) as exc:
        connection.rollback()
        print(f"Could not add asset: {exc}")


def link_asset_to_incident(connection):
    incident_id = ask_int("Incident ID: ", 1)
    asset_id = ask_int("Asset ID: ", 1)
    issue = ask_text("Describe the asset issue: ")
    try:
        run_query(
            connection,
            """
            INSERT INTO incident_asset (incident_id, asset_id, issue_description)
            VALUES (%s, %s, %s)
            """,
            (incident_id, asset_id, issue)
        )
        connection.commit()
        print("Asset linked to incident.")
    except Error as exc:
        connection.rollback()
        print(f"Could not link asset: {exc}")


# ---------------------------------------------------------------------
# USER / TECHNICIAN LOOKUPS
# ---------------------------------------------------------------------

def view_users(connection):
    rows = run_query(
        connection,
        """
        SELECT u.user_id, u.full_name, u.email, r.role_name,
               d.department_name, u.is_active
        FROM user_account u
        JOIN role r ON u.role_id = r.role_id
        JOIN department d ON u.department_id = d.department_id
        ORDER BY u.user_id
        """,
        fetch="all"
    )
    print_rows(rows)


def add_user(connection):
    print("\nADD USER")
    full_name = ask_text("Full name: ")
    email = ask_text("Email: ")
    phone = ask_text("Phone (optional): ", True)
    role_id = ask_int("Role ID: ", 1)
    department_id = ask_int("Department ID: ", 1)

    try:
        run_query(
            connection,
            """
            INSERT INTO user_account
                (role_id, department_id, full_name, email, phone)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (role_id, department_id, full_name, email, phone or None)
        )
        connection.commit()
        print("User added successfully.")
    except Error as exc:
        connection.rollback()
        print(f"Could not add user: {exc}")


def view_technicians(connection):
    rows = run_query(
        connection,
        """
        SELECT t.user_id AS technician_user_id, u.full_name,
               t.specialization, st.team_name
        FROM technician t
        JOIN user_account u ON t.user_id = u.user_id
        JOIN support_team st ON t.team_id = st.team_id
        ORDER BY u.user_id
        """,
        fetch="all"
    )
    print_rows(rows)


# ---------------------------------------------------------------------
# REPORTS
# ---------------------------------------------------------------------

def report_technician_workload(connection):
    rows = run_query(
        connection,
        "SELECT * FROM vw_technician_workload ORDER BY assigned_incidents DESC",
        fetch="all"
    )
    print_rows(rows)


def report_category_summary(connection):
    rows = run_query(
        connection,
        """
        SELECT c.category_name, COUNT(i.incident_id) AS total_incidents
        FROM incident_category c
        LEFT JOIN incident i ON c.category_id = i.category_id
        GROUP BY c.category_id, c.category_name
        ORDER BY total_incidents DESC
        """,
        fetch="all"
    )
    print_rows(rows)


def report_sla_status(connection):
    rows = run_query(
        connection,
        """
        SELECT i.incident_id, i.title, p.priority_name, s.status_name,
               st.response_due, st.resolution_due,
               st.response_breached, st.resolution_breached
        FROM sla_tracking st
        JOIN incident i ON st.incident_id = i.incident_id
        JOIN priority p ON i.priority_id = p.priority_id
        JOIN incident_status s ON i.status_id = s.status_id
        ORDER BY st.resolution_due
        """,
        fetch="all"
    )
    print_rows(rows)


def report_resolution_performance(connection):
    rows = run_query(
        connection,
        """
        SELECT u.full_name AS technician,
               COUNT(r.resolution_id) AS resolved_incidents,
               ROUND(AVG(TIMESTAMPDIFF(MINUTE, i.created_at, r.resolution_time)), 2)
                   AS avg_resolution_minutes
        FROM technician t
        JOIN user_account u ON t.user_id = u.user_id
        LEFT JOIN resolution r ON t.user_id = r.resolved_by
        LEFT JOIN incident i ON r.incident_id = i.incident_id
        GROUP BY t.user_id, u.full_name
        ORDER BY resolved_incidents DESC
        """,
        fetch="all"
    )
    print_rows(rows)


# ---------------------------------------------------------------------
# MENU
# ---------------------------------------------------------------------

def show_menu():
    print("\n" + "=" * 62)
    print("          IT HELPDESK & INCIDENT MANAGEMENT SYSTEM")
    print("=" * 62)
    print("INCIDENT MANAGEMENT")
    print(" 1. Create new incident")
    print(" 2. View all incidents")
    print(" 3. View open incidents")
    print(" 4. View incident details and history")
    print(" 5. Update incident details")
    print(" 6. Assign technician")
    print(" 7. Update incident status")
    print(" 8. Record resolution")
    print(" 9. Escalate incident")
    print("10. Submit feedback")
    print("-" * 62)
    print("ASSET MANAGEMENT")
    print("11. View all assets")
    print("12. Add asset")
    print("13. Link asset to incident")
    print("-" * 62)
    print("USER MANAGEMENT")
    print("14. View all users")
    print("15. Add user")
    print("16. View technicians")
    print("-" * 62)
    print("REPORTS")
    print("17. Technician workload report")
    print("18. Incident category summary")
    print("19. SLA status report")
    print("20. Technician resolution performance")
    print(" 0. Exit")
    print("=" * 62)


def main():
    connection = create_connection()
    if connection is None:
        sys.exit(1)

    actions = {
        "1": create_incident,
        "2": view_all_incidents,
        "3": view_open_incidents,
        "4": view_incident_details,
        "5": update_incident_details,
        "6": assign_technician,
        "7": update_incident_status,
        "8": record_resolution,
        "9": escalate_incident,
        "10": submit_feedback,
        "11": view_assets,
        "12": add_asset,
        "13": link_asset_to_incident,
        "14": view_users,
        "15": add_user,
        "16": view_technicians,
        "17": report_technician_workload,
        "18": report_category_summary,
        "19": report_sla_status,
        "20": report_resolution_performance,
    }

    try:
        while True:
            show_menu()
            choice = input("Enter your choice: ").strip()

            if choice == "0":
                print("Closing database connection...")
                break

            action = actions.get(choice)
            if action is None:
                print("Invalid choice. Please select an option from the menu.")
                continue

            try:
                action(connection)
            except Error as exc:
                connection.rollback()
                print(f"Database error: {exc}")
            except (ValueError, KeyboardInterrupt):
                connection.rollback()
                print("Operation cancelled or invalid input.")
            except Exception as exc:
                connection.rollback()
                print(f"Unexpected error: {exc}")

            input("\nPress Enter to return to the main menu...")

    except KeyboardInterrupt:
        print("\nProgram interrupted.")
    finally:
        if connection.is_connected():
            connection.close()
            print("MySQL connection closed. Thank you for using the system!")


if __name__ == "__main__":
    main()
