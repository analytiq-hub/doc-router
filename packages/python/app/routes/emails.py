# emails.py

# Standard library imports
import asyncio
import logging
import os
import secrets
from datetime import datetime, timedelta, UTC
from typing import Optional
from enum import Enum

# Third-party imports
from fastapi import APIRouter, Depends, HTTPException, Query, Body, BackgroundTasks
from bson import ObjectId
from bson.errors import InvalidId
from pydantic import BaseModel
from bcrypt import hashpw, gensalt

# Local imports
import analytiq_data as ad
from app.password_policy import validate_password
from analytiq_data.org_permissions import BUILTIN_ADMIN, build_member_entry, builtin_permission_groups_document
from app import email_transport, email_utils
from app.auth import get_admin_user, get_current_user, is_system_admin, is_organization_admin
from app.models import User
from app.routes.payments import sync_customer
from app.deployment import default_org_type

# Configure logger
logger = logging.getLogger(__name__)

# Initialize FastAPI router
emails_router = APIRouter()

# Environment variables

# Email and Invitation models
class InvitationStatus(str, Enum):
    pending = "pending"
    accepted = "accepted"
    expired = "expired"

class CreateInvitationRequest(BaseModel):
    email: str
    organization_id: Optional[str] = None  # For future use

class InvitationResponse(BaseModel):
    id: str
    email: str
    status: InvitationStatus
    expires: datetime
    created_by: str
    created_at: datetime
    organization_id: Optional[str] = None
    organization_name: Optional[str] = None
    user_exists: Optional[bool] = None
    # Set only in the response to the admin who created the invitation: the link to share when
    # no email was sent (email not configured), or to copy anyway.
    invitation_url: Optional[str] = None
    email_sent: Optional[bool] = None

class ListInvitationsResponse(BaseModel):
    invitations: list[InvitationResponse]
    total_count: int
    skip: int

class AcceptInvitationRequest(BaseModel):
    name: Optional[str] = None
    password: Optional[str] = None

async def send_registration_verification_email_for_user(user_id: str) -> None:
    """Send verification email for newly registered users (no auth required)."""
    analytiq_client = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(analytiq_client)

    user = await db.users.find_one({"_id": ObjectId(user_id)})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if user.get("email_verified"):
        raise HTTPException(status_code=400, detail="Email already verified")

    token = f"ver_{secrets.token_urlsafe(32)}"
    expires = (datetime.now(UTC) + timedelta(hours=24)).replace(tzinfo=UTC)

    await db.email_verifications.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "token": token,
                "expires": expires,
                "email": user["email"],
            }
        },
        upsert=True,
    )

    verification_url = f"{ad.common.public_url()}/auth/verify-email?token={token}"

    html_content = email_utils.get_verification_email_content(
        verification_url=verification_url,
        site_url=ad.common.public_url(),
        user_name=user.get("name"),
    )

    try:
        await email_utils.send_email(
            analytiq_client,
            to_email=user["email"],
            subject=email_utils.get_email_subject("verification"),
            content=html_content,
        )
    except email_transport.EmailNotConfiguredError:
        # Registration is refused without email (account_auth), so this is only reached directly.
        logger.info(f"Verification email for user {user_id} not sent: email is not configured")


# Email verification endpoints
@emails_router.post("/v0/account/email/verification/register/{user_id}", tags=["account/email"])
async def send_registration_verification_email(user_id: str):
    await send_registration_verification_email_for_user(user_id)
    return {"message": "Registration email sent"}

@emails_router.post("/v0/account/email/verification/send/{user_id}", tags=["account/email"])
async def send_verification_email(
    user_id: str,
    current_user: User = Depends(get_admin_user)
):
    """Send verification email (admin only)"""
    analytiq_client = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(analytiq_client)

    user = await db.users.find_one({"_id": ObjectId(user_id)})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
        
    if user.get("email_verified"):
        raise HTTPException(status_code=400, detail="Email already verified")

    if not await email_transport.email_enabled(analytiq_client):
        raise HTTPException(
            status_code=400,
            detail="Email is not configured: mark the user's email as verified instead, or set up SMTP.",
        )

    # Generate verification token
    token = f"ver_{secrets.token_urlsafe(32)}"
    # Ensure expiration time is stored with UTC timezone
    expires = (datetime.now(UTC) + timedelta(hours=24)).replace(tzinfo=UTC)
    
    # Store verification token
    await db.email_verifications.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "token": token,
                "expires": expires,
                "email": user["email"]
            }
        },
        upsert=True
    )
        
    verification_url = f"{ad.common.public_url()}/auth/verify-email?token={token}"
    
    # Get email content from template
    html_content = email_utils.get_verification_email_content(
        verification_url=verification_url,
        site_url=ad.common.public_url(),
        user_name=user.get("name")
    )
        
    # Use the send_email utility function instead of direct SES client call
    await email_utils.send_email(
        analytiq_client,
        to_email=user["email"],
        subject=email_utils.get_email_subject("verification"),
        content=html_content,
    )

    return {"message": "Verification email sent"}

@emails_router.post("/v0/account/email/verification/{token}", tags=["account/email"])
async def verify_email(token: str, background_tasks: BackgroundTasks):
    """Verify email address using token"""
    logger.info(f"Verifying email with token: {token}")
    db = ad.common.get_async_db()

    # Find verification record
    verification = await db.email_verifications.find_one({"token": token})
    if not verification:
        logger.info(f"No verification record found for token: {token}")
        raise HTTPException(status_code=400, detail="Invalid verification token")
        
    # Check if token expired
    # Convert stored expiration to UTC for comparison
    stored_expiry = verification["expires"].replace(tzinfo=UTC)
    if stored_expiry < datetime.now(UTC):
        logger.info(f"Verification token expired: {stored_expiry} < {datetime.now(UTC)}")
        raise HTTPException(status_code=400, detail="Verification token expired")
    
    # Update user's email verification status
    updated_user = await db.users.find_one_and_update(
        {"_id": ObjectId(verification["user_id"])},
        {"$set": {"email_verified": True}},
        return_document=True
    )

    if not updated_user:
        logger.info(f"Failed to verify email for user {verification['user_id']}")
        raise HTTPException(status_code=404, detail="User not found")

    # Ensure a default individual organization exists for the verified user
    # If none exists, create one and sync payments customer
    existing_org = await db.organizations.find_one({
        "members.user_id": str(updated_user["_id"]),
        "type": default_org_type()
    })
    if not existing_org:
        org_insert_result = await db.organizations.insert_one({
            "name": updated_user.get("email"),
            "permission_groups": builtin_permission_groups_document(),
            "members": [build_member_entry(str(updated_user["_id"]), permission_group_ids=[BUILTIN_ADMIN])],
            "type": default_org_type(),
            "created_at": datetime.now(UTC),
            "updated_at": datetime.now(UTC)
        })
        logger.info(f"Created default individual organization for user {updated_user['_id']}")
        try:
            await sync_customer(db=db, org_id=str(org_insert_result.inserted_id))
        except Exception as e:
            logger.warning(f"Failed to sync payments customer for org {org_insert_result.inserted_id}: {e}")
    else:
        logger.info(f"Default individual organization already exists for user {updated_user['_id']}")

    # Allow the user to re-verify their email for 1 minute
    logger.info(f"Scheduling deletion of verification record for token: {token}")
    async def delete_verification_later():
        await asyncio.sleep(60)  # Wait 60 seconds
        await db.email_verifications.delete_one({"token": token})
        logger.info(f"Deleted verification record for token: {token}")

    background_tasks.add_task(delete_verification_later)
    
    return {"message": "Email verified successfully"}

# Invitation endpoints
@emails_router.post("/v0/account/email/invitations", response_model=InvitationResponse, tags=["account/email"])
async def create_invitation(
    invitation: CreateInvitationRequest,
    current_user: User = Depends(get_current_user)
):
    """Create a new invitation (system admin, or org admin for org invitations)."""
    logger.info(f"Got invitation request: {invitation}")
    analytiq_client = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(analytiq_client)

    org_oid = None
    if invitation.organization_id:
        try:
            org_oid = ObjectId(invitation.organization_id)
        except InvalidId:
            raise HTTPException(status_code=400, detail="Invalid organization_id")

    is_sys_admin = await is_system_admin(current_user.user_id)
    if invitation.organization_id:
        if not is_sys_admin and not await is_organization_admin(
            invitation.organization_id, current_user.user_id
        ):
            raise HTTPException(
                status_code=403,
                detail="Not authorized to invite users to this organization",
            )
    elif not is_sys_admin:
        raise HTTPException(status_code=403, detail="Admin access required")

    # Check if email already registered, if so, set user_exists to True
    existing_user = await db.users.find_one({"email": invitation.email})
    if existing_user:
        user_exists = True
    else:
        user_exists = False
    
    if user_exists:
        if invitation.organization_id:
            # Check if user is already in the organization
            org = await db.organizations.find_one({
                "_id": org_oid,
                "members.user_id": str(existing_user["_id"]),
            })
            if org:
                raise HTTPException(status_code=400, detail="User is already a member of this organization")
        else:
            # User already exists, and this is not an org invitation
            raise HTTPException(status_code=400, detail="User already exists")

    # If there's an existing pending invitation for the same organization, invalidate it
    query = {
        "email": invitation.email,
        "status": "pending",
        "expires": {"$gt": datetime.now(UTC)}
    }
    
    # Only add organization_id to query if it exists
    if invitation.organization_id:
        query["organization_id"] = invitation.organization_id
    else:
        # If this is not an org invitation, only invalidate other non-org invitations
        query["organization_id"] = {"$exists": False}

    await db.invitations.update_many(
        query,
        {"$set": {"status": "invalidated"}}
    )

    # Generate invitation token
    token = f"inv_{secrets.token_urlsafe(32)}"
    expires = datetime.now(UTC) + timedelta(hours=24)
    
    # Create invitation document
    invitation_doc = {
        "email": invitation.email,
        "token": token,
        "status": "pending",
        "expires": expires,
        "created_by": current_user.user_id,
        "created_at": datetime.now(UTC),
        "user_exists": user_exists
    }
    
    # Get organization name if this is an org invitation
    organization_name = None
    if invitation.organization_id:
        invitation_doc["organization_id"] = invitation.organization_id
        
        org = await db.organizations.find_one({"_id": org_oid})
        if org:
            organization_name = org["name"]
    
    result = await db.invitations.insert_one(invitation_doc)
    invitation_doc["id"] = str(result.inserted_id)
    
    # Send invitation email
    invitation_url = f"{ad.common.public_url()}/auth/accept-invitation?token={token}"
    html_content = email_utils.get_invitation_email_content(
        invitation_url=invitation_url,
        site_url=ad.common.public_url(),
        expires=expires,
        organization_name=organization_name
    )
    
    invitation_doc["invitation_url"] = invitation_url
    if not await email_transport.email_enabled(analytiq_client):
        # No email transport: keep the invitation; the admin shares the link (Phase 1a).
        logger.info(f"Invitation {invitation_doc['id']} created without email: email is not configured")
        return InvitationResponse(**invitation_doc, email_sent=False)

    try:
        await email_utils.send_email(
            analytiq_client,
            to_email=invitation.email,
            subject=email_utils.get_email_subject("invitation"),
            content=html_content,
        )
        return InvitationResponse(**invitation_doc, email_sent=True)
    except Exception as e:
        logger.error(f"Failed to send invitation email: {str(e)}")
        # Delete invitation if email fails
        await db.invitations.delete_one({"_id": result.inserted_id})
        raise HTTPException(
            status_code=500,
            detail=f"Failed to send invitation email: {str(e)}"
        )

@emails_router.get("/v0/account/email/invitations", response_model=ListInvitationsResponse, tags=["account/email"])
async def list_invitations(
    skip: int = Query(0),
    limit: int = Query(10),
    current_user: User = Depends(get_admin_user)
):
    """List all invitations (admin only)"""
    db = ad.common.get_async_db()
    query = {}
    total_count = await db.invitations.count_documents(query)
    cursor = db.invitations.find(query).skip(skip).limit(limit)
    invitations = await cursor.to_list(None)
    
    return ListInvitationsResponse(
        invitations=[
            InvitationResponse(
                id=str(inv["_id"]),
                email=inv["email"],
                status=inv["status"],
                expires=inv["expires"],
                created_by=inv["created_by"],
                created_at=inv["created_at"],
                organization_id=inv.get("organization_id"),
                organization_role=inv.get("organization_role")
            )
            for inv in invitations
        ],
        total_count=total_count,
        skip=skip
    )

@emails_router.get("/v0/account/email/invitations/{token}", response_model=InvitationResponse, tags=["account/email"])
async def get_invitation(token: str):
    """Get invitation details by token"""
    db = ad.common.get_async_db()
    invitation = await db.invitations.find_one({
        "token": token,
        "status": "pending"
    })
    
    if not invitation:
        raise HTTPException(
            status_code=404,
            detail="Invalid or expired invitation"
        )
        
    # Ensure both datetimes are timezone-aware for comparison
    invitation_expires = invitation["expires"].replace(tzinfo=UTC)
    if invitation_expires < datetime.now(UTC):
        await db.invitations.update_one(
            {"_id": invitation["_id"]},
            {"$set": {"status": "expired"}}
        )
        raise HTTPException(
            status_code=400,
            detail="Invitation has expired"
        )

    # Check if user already exists
    user_exists = await db.users.find_one({"email": invitation["email"]}) is not None

    # Get organization name if this is an org invitation
    organization_name = None
    if invitation.get("organization_id"):
        org = await db.organizations.find_one({"_id": ObjectId(invitation["organization_id"])})
        if org:
            organization_name = org["name"]
    
    return InvitationResponse(
        id=str(invitation["_id"]),
        email=invitation["email"],
        status=invitation["status"],
        expires=invitation["expires"],
        created_by=invitation["created_by"],
        created_at=invitation["created_at"],
        organization_id=invitation.get("organization_id"),
        organization_name=organization_name,  # Add organization name
        user_exists=user_exists  # Add user existence status
    )

@emails_router.post("/v0/account/email/invitations/{token}/accept", tags=["account/email"])
async def accept_invitation(
    token: str,
    data: AcceptInvitationRequest = Body(...)  # Change to use AcceptInvitationRequest
):
    """Accept an invitation and create user account if needed"""
    logger.info(f"Accepting invitation with token: {token}")
    db = ad.common.get_async_db()
    # Find and validate invitation
    invitation = await db.invitations.find_one({
        "token": token,
        "status": "pending"
    })
    
    if not invitation:
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired invitation"
        )
        
    # Ensure both datetimes are timezone-aware for comparison
    invitation_expires = invitation["expires"].replace(tzinfo=UTC)
    if invitation_expires < datetime.now(UTC):
        await db.invitations.update_one(
            {"_id": invitation["_id"]},
            {"$set": {"status": "expired"}}
        )
        raise HTTPException(
            status_code=400,
            detail="Invitation has expired"
        )
    
    # Check if user already exists
    existing_user = await db.users.find_one({"email": invitation["email"]})
    
    if existing_user:
        user_id = str(existing_user["_id"])
        
        # If this is an organization invitation, add user to the organization
        if invitation.get("organization_id"):
            # Check if user is already in the organization
            org = await db.organizations.find_one({
                "_id": ObjectId(invitation["organization_id"]),
                "members.user_id": user_id
            })
            
            if org:
                raise HTTPException(
                    status_code=400,
                    detail="User is already a member of this organization"
                )
            
            # Add user to organization
            await db.organizations.update_one(
                {"_id": ObjectId(invitation["organization_id"])},
                {
                    "$push": {
                        "members": build_member_entry(user_id),
                    }
                },
            )
        
        # Mark invitation as accepted
        await db.invitations.update_one(
            {"_id": invitation["_id"]},
            {"$set": {"status": "accepted"}}
        )
        
        return {"message": "User added to organization successfully"}
    
    # Create new user account if they don't exist
    if not data.name or not data.password:
        raise HTTPException(
            status_code=400,
            detail="Name and password are required for new accounts"
        )

    validate_password(data.password)
    hashed_password = hashpw(data.password.encode(), gensalt(12))
    user_doc = {
        "email": invitation["email"],
        "name": data.name,
        "password": hashed_password.decode(),
        "email_verified": True,  # Auto-verify since it's from invitation
        "created_at": datetime.now(UTC)
    }
    
    try:
        result = await db.users.insert_one(user_doc)
        user_id = str(result.inserted_id)
        
        # If organization invitation, add to organization
        if invitation.get("organization_id"):
            org_id = invitation["organization_id"]
            await db.organizations.update_one(
                {"_id": ObjectId(org_id)},
                {"$push": {"members": build_member_entry(user_id)}},
            )
        else:
            # Create default individual organization
            result = await db.organizations.insert_one({
                "name": invitation["email"],
                "permission_groups": builtin_permission_groups_document(),
                "members": [build_member_entry(user_id, permission_group_ids=[BUILTIN_ADMIN])],
                "type": default_org_type(),
                "created_at": datetime.now(UTC),
                "updated_at": datetime.now(UTC)
            })

            org_id = str(result.inserted_id)

        # Sync the organization (local and Stripe if configured)
        await sync_customer(db=db, org_id=org_id)
        
        # Mark invitation as accepted
        await db.invitations.update_one(
            {"_id": invitation["_id"]},
            {"$set": {"status": "accepted"}}
        )
        
        return {"message": "Account created successfully"}
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to create account: {str(e)}"
        )


# --- Email settings (sysadmin): transport, SMTP, test email (Phase 1a) ---------------------------

class SmtpSettings(BaseModel):
    host: str
    port: int
    username: str = ""
    from_email: str = ""
    security: str = "starttls"
    has_password: bool = False


class EmailSettingsResponse(BaseModel):
    transport: str  # "ses" | "smtp" | "none": what sending uses right now
    forced_transport: Optional[str] = None  # set when EMAIL_TRANSPORT overrides the choice
    ses_from_email: Optional[str] = None
    smtp: Optional[SmtpSettings] = None


class SmtpSettingsUpdate(BaseModel):
    host: str
    port: int = ad.cloud.SMTP_DEFAULT_PORT
    username: str = ""
    # None keeps the stored password; "" clears it.
    password: Optional[str] = None
    from_email: str = ""
    security: str = "starttls"


class TestEmailRequest(BaseModel):
    to_email: str


async def _email_settings_response(analytiq_client) -> EmailSettingsResponse:
    smtp = await ad.cloud.get_smtp_config(analytiq_client)
    return EmailSettingsResponse(
        transport=await email_transport.get_email_transport(analytiq_client),
        forced_transport=email_transport.forced_transport(),
        ses_from_email=email_transport.ses_from_email() or None,
        smtp=SmtpSettings(
            host=smtp["host"],
            port=smtp["port"],
            username=smtp["username"],
            from_email=smtp["from_email"],
            security=smtp["security"],
            has_password=bool(smtp["password"]),
        ) if smtp else None,
    )


@emails_router.get("/v0/account/email/settings", response_model=EmailSettingsResponse, tags=["account/email"])
async def get_email_settings(current_user: User = Depends(get_admin_user)):
    """Email transport in use and the SMTP settings (sysadmin; the password is never returned)."""
    return await _email_settings_response(ad.common.get_analytiq_client())


@emails_router.put("/v0/account/email/smtp", response_model=EmailSettingsResponse, tags=["account/email"])
async def put_smtp_settings(body: SmtpSettingsUpdate, current_user: User = Depends(get_admin_user)):
    """Save the SMTP settings (sysadmin). They take effect immediately (no restart)."""
    host = body.host.strip()
    if not host:
        raise HTTPException(status_code=400, detail="SMTP host is required")
    if not 1 <= body.port <= 65535:
        raise HTTPException(status_code=400, detail="SMTP port must be between 1 and 65535")
    security = body.security.strip().lower()
    if security not in ad.cloud.SMTP_SECURITY_VALUES:
        raise HTTPException(status_code=400, detail="security must be one of: starttls, ssl, none")
    if not body.from_email.strip() and not body.username.strip():
        raise HTTPException(status_code=400, detail="Set a 'from' address (or a username to send as)")
    analytiq_client = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(analytiq_client)
    await ad.cloud.save_smtp_config(
        db,
        {"host": host, "port": body.port, "username": body.username, "from_email": body.from_email, "security": security},
        password=body.password,
    )
    logger.info(f"SMTP settings saved by {current_user.user_id} (host {host}, port {body.port}, security {security})")
    return await _email_settings_response(analytiq_client)


@emails_router.delete("/v0/account/email/smtp", response_model=EmailSettingsResponse, tags=["account/email"])
async def delete_smtp_settings(current_user: User = Depends(get_admin_user)):
    """Remove the SMTP settings (sysadmin): email falls back to SES (if configured) or none."""
    analytiq_client = ad.common.get_analytiq_client()
    await ad.cloud.delete_smtp_config(ad.common.get_async_db(analytiq_client))
    return await _email_settings_response(analytiq_client)


@emails_router.post("/v0/account/email/test", tags=["account/email"])
async def send_test_email(body: TestEmailRequest, current_user: User = Depends(get_admin_user)):
    """Send a test email through the current transport (sysadmin)."""
    analytiq_client = ad.common.get_analytiq_client()
    transport = await email_transport.get_email_transport(analytiq_client)
    if transport == "none":
        raise HTTPException(status_code=400, detail="Email is not configured")
    try:
        await email_utils.send_email(
            analytiq_client,
            to_email=body.to_email.strip(),
            subject=email_utils.get_email_subject("test"),
            content=email_utils.get_test_email_content(transport),
        )
    except email_transport.EmailNotConfiguredError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Sending the test email failed: {e}") from None
    return {"message": f"Test email sent via {transport}", "transport": transport}
