"""Run the actual P0008 release, carry its open task to the current product and post it once."""
from p0009_event_upgrade import AFTER, BEFORE, upgrade_case

CLOSED = "2f46afad37d0375b50861e020e724ab9e6b4112e"


def test_p0008_receiving_in_flight(temp_databases, tmp_path):
    compatible = """
assert db.scalar(text('select count(*) from inbound_order where partner_id is not null or partner_snapshot is not null'))==0
"""
    upgrade_case(
        temp_databases, tmp_path, CLOSED, "0077", "0083", BEFORE, compatible + AFTER,
        extra=("warehouse_task", "receipt", "receipt_line", "inventory_identity")
    )
