from app.core.exceptions.base import ForbiddenException
from uuid import UUID
from fastapi import Request
from fastapi.responses import HTMLResponse
from app.modules.dependencies import GetHandler
from app.web.framework.renderer import Renderer
from app.web.framework.helpers import WebHelper
from app.core.exceptions.base import ValidateError
from fastapi.responses import Response, RedirectResponse
from app.modules.administration.domain.enums import Role

from app.modules.common.address.application.command import CreateAddressCommand, UpdateAddressCommand
from app.modules.common.bank.application.command import CreateBankAccountCommand, UpdateBankAccountCommand
from app.modules.administration.application.command import CreateUserCommand, ListUsersQuery, GetUserQuery, UpdateUserCommand
from app.modules.support.application.command import SetAdminTeamCommand

class SubAdminController:

    @staticmethod
    async def list_page(
        request: Request,
        page: int = 1,
        limit: int = 10,
        search: str = "",
    ):
        user = request.state.user
        if user.role_type not in {Role.SUPER_ADMIN, Role.ADMIN}:
            raise ForbiddenException("You are not authorized to access this page")

        handler = GetHandler.user_handler(request)

        users = []
        if user.role_type == Role.SUPER_ADMIN:
            admins = await handler.list(ListUsersQuery(page=1, size=1000, role=Role.ADMIN, owner=user))
            subadmins = await handler.list(ListUsersQuery(page=1, size=1000, role=Role.SUB_ADMIN, owner=user))
            users = admins + subadmins
        else:
            users = await handler.list(ListUsersQuery(page=1, size=1000, role=Role.SUB_ADMIN, owner=user))

        if search.strip():
            pat = search.strip().lower()
            users = [u for u in users if pat in u.name.lower() or pat in u.email.lower()]

        total_items = len(users)
        total_pages = (total_items + limit - 1) // limit if total_items > 0 else 1
        paginated_users = users[(page - 1) * limit : page * limit]

        return Renderer.page(
            request=request,
            template="pages/sub_admin/list.html",
            model={
                "items": paginated_users,
                "page": page,
                "limit": limit,
                "total_pages": total_pages,
                "search": search,
                "role_type": user.role_type,
            },
        )

    @staticmethod
    async def create_page(request: Request):
        user = request.state.user
        if user.role_type not in {Role.SUPER_ADMIN, Role.ADMIN}:
            raise ForbiddenException("You are not authorized to access this page")

        allowed_roles = []
        if user.role_type == Role.SUPER_ADMIN:
            allowed_roles = [
                {"value": Role.ADMIN.value, "label": "Admin"},
                {"value": Role.SUB_ADMIN.value, "label": "Sub Admin"},
            ]
        elif user.role_type == Role.ADMIN:
            allowed_roles = [
                {"value": Role.SUB_ADMIN.value, "label": "Sub Admin"},
            ]

        return Renderer.page(
            request=request,
            template="pages/sub_admin/create_edit.html",
            model={
                "allowed_roles": allowed_roles,
                **await SubAdminController._support_team_model(request, user),
            },
        )

    @staticmethod
    async def create_post(request: Request):
        user = request.state.user
        if user.role_type not in {Role.SUPER_ADMIN, Role.ADMIN}:
            raise ForbiddenException("You are not authorized to access this page")

        form_data = await request.form()
        name = form_data.get("name")
        email = form_data.get("email")
        password = form_data.get("password")
        role_val = int(form_data.get("role"))
        mobile = form_data.get("mobile")

        if user.role_type == Role.ADMIN and role_val != Role.SUB_ADMIN.value:
            raise ValidateError("You are only allowed to create Sub Admin")

        profile_image = form_data.get("profile_image")
        if profile_image and not profile_image.filename:
            profile_image = None

        command = CreateUserCommand(
            name=name,
            email=email,
            password_hash=password,
            role=Role(role_val),
            mobile=mobile,
            is_active=True,
            created_by=user.id,
            profile_image=profile_image,
        )

        address_line = form_data.get("address_line")
        city = form_data.get("city")
        state_val = form_data.get("state")
        pincode = form_data.get("pincode")

        address_command = None
        if address_line or city or state_val or pincode:
            address_command = CreateAddressCommand(
                line=address_line or "",
                city=city or "",
                state=state_val or "",
                pincode=pincode or "",
            )

        bank_name = form_data.get("bank_name")
        account_holder = form_data.get("account_holder")
        account_number = form_data.get("account_number")
        ifsc_code = form_data.get("ifsc_code")
        upi_id = form_data.get("upi_id")

        bank_command = None
        if bank_name or account_holder or account_number or ifsc_code or upi_id:
            bank_command = CreateBankAccountCommand(
                bank_name=bank_name or "",
                account_holder=account_holder or "",
                account_number=account_number or "",
                ifsc_code=ifsc_code or "",
                upi_id=upi_id or None,
            )

        profile_service = GetHandler.profile_service(request)
        async with profile_service._database.transaction():
            result = await profile_service.create(
                user_data=command,
                address_data=address_command,
                bank_data=bank_command,
                role=Role(role_val),
            )
            # Self Brand: only Super Admin sets it, and only on an Admin
            if result and result.user and SubAdminController._sets_brand(user, role_val):
                await profile_service.save_brand(
                    admin_id=result.user.id,
                    enabled=SubAdminController._brand_enabled(form_data),
                    logo=form_data.get("brand_logo"),
                    uploaded_by=user.id,
                )
            if result and result.user:
                await SubAdminController._save_support_team(request, user, result.user.id, role_val, form_data)

        if result and result.user:
            return SubAdminController._done(request, "/sub-admins")

        return Renderer.empty().error("Unable to create user").build()

    @staticmethod
    async def delete_post(request: Request, user_id: UUID):
        user = request.state.user
        if user.role_type not in {Role.SUPER_ADMIN, Role.ADMIN}:
            return HTMLResponse("Unauthorized", status_code=403)

        handler = GetHandler.user_handler(request)
        target_user = await handler.get(GetUserQuery(id=user_id))
        if not SubAdminController._manages(user, target_user):
            return HTMLResponse("Unauthorized", status_code=403)

        from app.modules.administration.application.command import DeleteUserCommand
        await handler.delete(DeleteUserCommand(id=user_id, deleted_by=user.id))
        
        redirect_url = request.query_params.get("redirect")
        if request.headers.get("HX-Request"):
            if redirect_url:
                return Response(headers={"HX-Redirect": redirect_url})
            return Renderer.empty().success("Successfully deleted").build()

        return RedirectResponse("/sub-admins", status_code=303)

    @staticmethod
    async def validate_email(request: Request, email: str):
        handler = GetHandler.user_handler(request)
        is_available = not await handler._repository.exists_email(email.strip().lower())
        if is_available:
            return HTMLResponse('<h6 style="color:green">Email available</h6>')
        return HTMLResponse('<h6 style="color:red">Email already in use</h6>')

    @staticmethod
    async def view_page(request: Request, user_id: UUID):
        user = request.state.user
        if user.role_type not in {Role.SUPER_ADMIN, Role.ADMIN}:
            raise ForbiddenException("You are not authorized to access this page")

        profile_service = GetHandler.profile_service(request)
        profile = await profile_service.get_profile(user_id)

        if not SubAdminController._manages(user, profile.user):
            raise ForbiddenException("You are not authorized to view this profile")

        # Excel column order (Phase 24): own, or an Admin / Sub Admin this user manages
        column_layout_url = None
        if str(profile.user.id) == str(user.id):
            column_layout_url = "/sub-admins/column-layout"
        elif int(profile.user.role) in (Role.ADMIN.value, Role.SUB_ADMIN.value):
            column_layout_url = f"/sub-admins/column-layout?user_id={profile.user.id}"

        return Renderer.page(
            request=request,
            template="pages/sub_admin/view.html",
            model={
                "user": profile.user,
                "address": profile.address,
                "bank_account": profile.bank_account,
                "column_layout_url": column_layout_url,
            },
        )

    @staticmethod
    async def edit_page(request: Request, user_id: UUID):
        user = request.state.user
        if user.role_type not in {Role.SUPER_ADMIN, Role.ADMIN}:
            raise ForbiddenException("You are not authorized to access this page")

        profile_service = GetHandler.profile_service(request)
        profile = await profile_service.get_profile(user_id)
        if not SubAdminController._manages(user, profile.user):
            raise ForbiddenException("You are not authorized to edit this profile")

        allowed_roles = []
        if user.role_type == Role.SUPER_ADMIN:
            allowed_roles = [
                {"value": Role.ADMIN.value, "label": "Admin"},
                {"value": Role.SUB_ADMIN.value, "label": "Sub Admin"},
            ]
        elif user.role_type == Role.ADMIN:
            allowed_roles = [
                {"value": Role.SUB_ADMIN.value, "label": "Sub Admin"},
            ]

        return Renderer.page(
            request=request,
            template="pages/sub_admin/create_edit.html",
            model={
                "user": profile.user,
                "address": profile.address,
                "bank": profile.bank_account,
                "allowed_roles": allowed_roles,
                "is_edit": True,
                **await SubAdminController._support_team_model(request, user, user_id),
            },
        )

    @staticmethod
    async def edit_post(request: Request, user_id: UUID):
        user = request.state.user
        if user.role_type not in {Role.SUPER_ADMIN, Role.ADMIN}:
            raise ForbiddenException("You are not authorized to access this page")

        form_data = await request.form()
        name = form_data.get("name")
        email = form_data.get("email")
        password = form_data.get("password")
        role_val = int(form_data.get("role"))
        mobile = form_data.get("mobile")

        if user.role_type == Role.ADMIN and role_val != Role.SUB_ADMIN.value:
            raise ValidateError("You are only allowed to update Sub Admin")

        profile_service = GetHandler.profile_service(request)
        # Address / bank are updated by their own ids, so look up the user's existing records
        existing = await profile_service.get_profile(user_id)
        if not SubAdminController._manages(user, existing.user):
            raise ForbiddenException("You are not authorized to edit this profile")

        # Handle image upload if a new file is uploaded
        profile_image = form_data.get("profile_image")


        command = UpdateUserCommand(
            id=user_id,
            name=name,
            email=email,
            password_hash=password if password else None,
            role=Role(role_val),
            mobile=mobile,
            is_active=True,
            profile_image=profile_image,
        )

        address_fields = dict(
            line=form_data.get("address_line") or "",
            city=form_data.get("city") or "",
            state=form_data.get("state") or "",
            pincode=form_data.get("pincode") or "",
        )
        bank_fields = dict(
            bank_name=form_data.get("bank_name") or "",
            account_holder=form_data.get("account_holder") or "",
            account_number=form_data.get("account_number") or "",
            ifsc_code=form_data.get("ifsc_code") or "",
            upi_id=form_data.get("upi_id") or None,
        )
        has_address = any(address_fields.values())
        has_bank = any(bank_fields.values())

        address_command = None
        if has_address and existing.address:
            address_command = UpdateAddressCommand(id=existing.address.id, **address_fields)

        bank_command = None
        if has_bank and existing.bank_account:
            bank_command = UpdateBankAccountCommand(id=existing.bank_account.id, **bank_fields)

        async with profile_service._database.transaction():
            await profile_service.update(
                user_data=command,
                address_data=address_command,
                bank_data=bank_command,
            )

            # Self Brand: Super Admin sets it on an Admin; a user that is no longer
            # an Admin loses it (and its logo). An Admin editing never touches it.
            if SubAdminController._sets_brand(user, role_val):
                await profile_service.save_brand(
                    admin_id=user_id,
                    enabled=SubAdminController._brand_enabled(form_data),
                    logo=form_data.get("brand_logo"),
                    uploaded_by=user.id,
                )
            elif existing.user.self_brand or existing.user.brand_logo:
                await profile_service.save_brand(admin_id=user_id, enabled=False)
            await SubAdminController._save_support_team(request, user, user_id, role_val, form_data)

            # First time this user gets an address / bank account: create instead of update
            if has_address and not existing.address:
                await profile_service.create_address(
                    user_id=user_id,
                    address_data=CreateAddressCommand(**address_fields),
                )
            if has_bank and not existing.bank_account:
                await profile_service.create_bank_account(
                    user_id=user_id,
                    bank_data=CreateBankAccountCommand(user_id=user_id, **bank_fields),
                )

        return SubAdminController._done(request, "/sub-admins")

    @staticmethod
    def _manages(user, target) -> bool:
        """Super Admin manages every Admin / Sub Admin; an Admin only the Sub Admins it created."""
        if target is None:
            return False
        if user.role_type == Role.SUPER_ADMIN:
            return True
        return (
            user.role_type == Role.ADMIN
            and int(target.role) == Role.SUB_ADMIN.value
            and str(target.created_by) == str(user.id)
        )

    @staticmethod
    def _sets_brand(user, role_val: int) -> bool:
        """Self Brand is a Super Admin setting on Admin accounts only."""
        return user.role_type == Role.SUPER_ADMIN and role_val == Role.ADMIN.value

    @staticmethod
    def _brand_enabled(form_data) -> bool:
        return str(form_data.get("self_brand") or "").lower() in {"1", "on", "true", "yes"}

    @staticmethod
    async def _support_team_model(request: Request, user, admin_id: UUID | None = None) -> dict:
        """The Support team dropdown (Super Admin only); a disabled team stays listed while it is the current one."""
        if user.role_type != Role.SUPER_ADMIN:
            return {}
        teams, current = await GetHandler.support_team_handler(request).admin_team_options(admin_id, user)
        options = [(str(team.id), f"{team.name} ({team.code})") for team in teams]
        if current is not None and not current.is_active:
            options.append((str(current.id), f"{current.name} ({current.code}) - disabled"))
        return {"support_teams": options, "support_team_id": str(current.id) if current else None}

    @staticmethod
    async def _save_support_team(request: Request, user, admin_id: UUID, role_val: int, form_data) -> None:
        """Super Admin sets it, on an Admin only; a user that is no longer an Admin loses it."""
        if user.role_type != Role.SUPER_ADMIN:
            return
        team_id = None
        if role_val == Role.ADMIN.value:
            if "support_team_id" not in form_data:
                return
            raw = str(form_data.get("support_team_id") or "").strip()
            try:
                team_id = UUID(raw) if raw else None
            except ValueError as exc:
                raise ValidateError("Choose a valid support team") from exc
        await GetHandler.support_team_handler(request).set_admin_team(
            SetAdminTeamCommand(admin_id=admin_id, team_id=team_id), user,
        )

    @staticmethod
    def _done(request: Request, url: str) -> Response:
        """After a successful save: HTMX forms navigate client-side, plain posts get a redirect."""
        if WebHelper.is_htmx(request):
            return Renderer.htmx_redirect(url=url)
        return Renderer.redirect(url)
