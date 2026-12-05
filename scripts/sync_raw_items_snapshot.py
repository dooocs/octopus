"""Refresh the admin's single-day preview from stored Supabase observations."""
import argparse
from datetime import date

from dotenv import load_dotenv

from infra.supabase import SupabaseRestClient


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, default=date.today())
    day = parser.parse_args().date.isoformat()
    count = SupabaseRestClient.from_env().rpc("octp_refresh_raw_snapshot", {"p_date": day})
    print(f"Supabase admin snapshot: date={day} rows={count}")


if __name__ == "__main__":
    main()
