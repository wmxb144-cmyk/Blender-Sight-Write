# SPDX-License-Identifier: GPL-3.0-or-later
"""Write MCP entry point."""
from write_api import mcp
from extras import register

register(mcp)
if __name__ == "__main__":
    import logging, maintenance
    try:
        maintenance.run(apply=True)
    except (ValueError, OSError) as error:
        logging.warning("Skipped maintenance: %s", error)
    mcp.run()
