from datetime import datetime, UTC
from bson import ObjectId
from typing import List
import logging
import os
import sys

from fastapi import HTTPException

# Set up the path first, before other imports
cwd = os.path.dirname(os.path.abspath(__file__))
sys.path.append(f"{cwd}/..")

from app.routes.teams import TeamUpdate

def validate_team_type_upgrade(current_type: str, new_type: str) -> bool:
    """
    Validate if the team type upgrade is allowed.
    
    Args:
        current_type: Current team type
        new_type: Requested new team type
    
    Returns:
        bool: True if upgrade is valid, False otherwise
    """
    valid_upgrades = {
        "individual": ["individual", "business", "enterprise"],
        "business": ["business", "enterprise"],
        "enterprise": ["enterprise"]
    }
    return new_type in valid_upgrades.get(current_type, [])
