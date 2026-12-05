# Support Module Upgrade Plan

> Status: **PLAN (approved nahi hua jab tak user na bole)** — code tabhi likhna jab user step bole.
> Date: 2026-12-05 · Branch per step: `feature/<issue>-<name>` from `develop`
> Rule: commit/push tabhi jab user kahe. Format `type(scope): #issue message`.

Har step ke baad: tests chalao, `/verify` se app check karo, user se OK lo, phir agla step.

## Order

| Step | Kaam | Size | Migration | Status |
|---|---|---|---|---|
| 1 | Self-assign permission | chhota | nahi | [x] code + tests done, user check baaki |
| 2 | Manager ka ticket description | chhota | 0014 | [x] code + tests done, user check baaki |
| 3 | Equipment: request, receive, approve | medium | 0015 | [x] code + tests done (resolve guard baad me), user check baaki |
| 4 | Requester signature | medium | 0016 | [x] code + tests + API docs done (resolve guard skipped by choice), user check baaki |
| 5 | Team chat (group + 1-to-1) | bada | 0017 | [x] code + tests done, browser check baaki |

## Decisions (user se confirm ho chuke)

- Self-assign: sirf **apni team ke unassigned** tickets. Dusre ka assigned ticket nahi chheen sakte.
- Chat: **apni team ka group + same-team 1-to-1**, text + file/photo. Cross-team DM nahi.
- Equipment: Manager list banata hai, member Received (photo/note) mark karta hai, Manager approve/reject karta hai.
- Signature: requester **mobile app me finger se draw**, PNG upload.

## Defaults (user ne alag nahi bola, badalna ho to batayein)

- Manager note **staff-only** hai, requester ko nahi dikhega.
- Equipment receive proof: photo **optional**, note optional.
- Resolve guard (signature / equipment pending to resolve block): **off by default**, setting se on.

## Common rules (har step par)

- Layers: `domain` -> `infrastructure` -> `application` -> `app/web/support` / `app/api/v1`. Template: `app/modules/support`.
- DI: repo `configurator.py::_repo_config`, handler `_handler_config`, accessor `dependencies.py`. Router me instantiate nahi.
- Time: sirf `app.core.clock.now_naive_ist()`.
- Writes: `async with database.transaction()`. Har change par timeline event + audit row.
- Naya permission: `domain/permissions.py` me enum + `PERMISSION_GROUPS` label; `ASSIGNABLE_PERMISSIONS` automatic.
- `ticket_handler.py` pehle hi ~1000 lines hai: bade naye kaam **alag handler file** me.
- UI: qt- theme (`theme.css`, `macros/ui.html`), calm blue look.
- Docs: `docs/SUPPORT_API.md` (mobile endpoints), `docs/DATABASE.md` (naye tables) update karo.
- Tests: pure rules ke unit tests + handler tests.

---

## Step 1: Self-assign permission

**Permission:** `support.ticket.self_assign` ("Take unassigned tickets themselves"). Kisi default role template me nahi; Manager role editor me tick karega.

Tasks:
- [ ] `domain/permissions.py`: `TICKET_SELF_ASSIGN` + `PERMISSION_GROUPS` ("Tickets") me entry.
- [ ] `domain/enums.py`: `AuditAction.TICKET_SELF_ASSIGNED`.
- [ ] `ticket_handler.py`: `self_assign(ticket_id)`. `assign()` ka logic reuse (event, status ASSIGNED, audit, emit), assignee = khud. Fail jab: ticket kisi ko assigned, route nahi hua, CLOSED, ya member us team ka nahi.
- [ ] Visibility fix: `navigation.py` (unassigned queue `any_of`), `ticket_handler._staff_can_see`, `application/audience.can_receive`, queue listing/counts me `TICKET_SELF_ASSIGN` ko unassigned dekhne ki permission maano.
- [ ] `ticket_command.py`: command; `tickets_controller.py` + `router.py`: POST `/support/tickets/{id}/self-assign`.
- [ ] `tickets/detail.html`: "Assign to me" button (permission + unassigned par hi).
- [ ] Tests: allowed, already assigned, closed, other team, permission missing.

## Step 2: Manager ka ticket description

**Permission:** `support.ticket.manager_note`. Staff-only pinned instruction, internal-notes thread se alag.

Tasks:
- [ ] Migration `0014`: `support_tickets` me `manager_note` (Text null), `manager_note_by`, `manager_note_at`.
- [ ] `models.py` + `entities.Ticket` fields; repository update.
- [ ] `EventType.MANAGER_NOTE` (`is_public=False`), purani value event `meta` me (history), `AuditAction.TICKET_MANAGER_NOTE_SET`.
- [ ] Handler `set_manager_note(ticket_id, text)` (empty = clear) + staff-only realtime `ticket.updated` change=`manager_note`.
- [ ] Controller + route; detail page par highlighted "Manager's instructions" card, Manager ko Edit.
- [ ] Tests.

## Step 3: Equipment (saaman) flow

**Flow:** `REQUESTED -> RECEIVED -> APPROVED` (ya `REJECTED`), baad me optional `RETURNED`.

**Permission:** `support.equipment.manage` (add/edit/remove/approve/reject). Receive: ticket ka **assigned member**, extra permission nahi.

Tasks:
- [ ] Migration `0015`: table `support_ticket_equipment` (`ticket_id`, `name`, `quantity`, `note`, `status`, `requested_by`, `received_by`, `received_at`, `receive_note`, `approved_by`, `approved_at`, `reject_reason`, `returned_at`, audit cols). `support_attachments` me nullable `equipment_id`.
- [ ] `domain/equipment_rules.py` (pure): legal moves + kaun kar sakta hai.
- [ ] `domain/entities.py`: `TicketEquipment`; `irepository.py` methods; `infrastructure/equipment_repository.py`.
- [ ] `application/equipment_handler.py`: `list`, `add_items`, `update_item`, `remove_item`, `mark_received` (+ proof via `attachment_service`), `approve`, `reject`, `mark_returned`.
- [ ] Events/audit enums; staff-only realtime (requester ko nahi).
- [ ] `web/support/equipment_controller.py` + routes.
- [ ] `tickets/_equipment_card.html` include in `detail.html`; role ke hisaab se buttons; proof thumbnail.
- [ ] Optional setting: pending equipment ho to RESOLVE block (default off).
- [ ] Tests.

## Step 4: Requester signature

**Flow:** member Request -> requester app me draw + PNG bhejta hai -> ticket par highlighted card.

**Permission:** `support.ticket.request_signature` (Technical Support template me default add).

Tasks:
- [ ] Migration `0016`: table `support_signature_requests` (`ticket_id`, `requested_by`, `requested_at`, `status` PENDING/SIGNED/DECLINED/CANCELLED, `signed_at`, `signature_attachment_id`, `signer_name`, `declined_reason`). Ek ticket par ek PENDING.
- [ ] Domain entity + rules; repository.
- [ ] `application/signature_handler.py`: `request`, `cancel`, `sign` (PNG only, size limit), `decline`, `get_for_requester`.
- [ ] Mobile API `api/v1/routers/support.py`: `GET /tickets/{id}/signature-request`, `POST .../sign` (multipart PNG), `POST .../decline`. Schemas me. `ticket_detail` response me signature status.
- [ ] Realtime: requester ko public event (request aayi), member ko signed event.
- [ ] Staff web: Request / Cancel button, highlighted signature card (image, "Signed by X at time"), timeline me highlighted event. CSS qt- theme.
- [ ] Optional setting: signature bina RESOLVE block (default off).
- [ ] `docs/SUPPORT_API.md` update.
- [ ] Tests.

## Step 5: Team chat

Ticket chat se **alag** system. **Permission:** `support.teamchat.use`.

Tasks:
- [ ] Migration `0017`: `support_chat_rooms` (`kind` TEAM/DIRECT, `team_id`, `direct_key` unique), `support_chat_members` (`room_id`, `user_id`, `last_read_message_id`), `support_chat_messages` (int id, `room_id`, `sender_user_id`, `body`, `client_request_id`, `created_at`, `deleted_at`). `support_attachments` me nullable `chat_message_id`.
- [ ] Data backfill: har existing team ka TEAM room + members; existing system roles ko `teamchat.use` (templates sirf naye teams par lagte hain). Naye team create par room auto.
- [ ] Domain entities/rules; repository.
- [ ] `application/team_chat_handler.py`: `list_rooms`, `open_direct` (same team only), `send`, `list_messages(after_id)`, `delete_own_message`, `mark_read`, attachments.
- [ ] Realtime: existing `support_ws.py` + event bus; naye events `chat.message`, `chat.read`, typing. `audience.py` me chat ke liye alag rule (sirf room members, ticket permission se nahi).
- [ ] Web: sidebar "Team chat" + unread badge; page `team_chat.html` (left rooms/members, right conversation), `team_chat.js`, CSS qt- theme.
- [ ] Audit: sirf room create / message delete; chat content nahi. Super Admin sab teams dekh sakta hai.
- [ ] Tests (same-team guard, audience, direct_key uniqueness).
