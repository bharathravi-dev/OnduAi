class Interrupted(Exception):
    """Raised to end a whole run, not one agent. The agent runtime lets it pass through untouched."""
