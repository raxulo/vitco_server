# Support — Signature (Mobile App Guide)

Support team ticket solve hone ke baad requester se signature maangti hai. Requester app me signature draw karke
PNG bhejta hai. Ye guide batati hai ki app me kya dikhana hai aur kaunsi API kab call karni hai.

Base URL: `/api/v1/support` · Auth: baaki support APIs wala hi login token (`Authorization: Bearer <token>`).
Response shape: `{ status, code, message, data }`.

---

## 1. Poora flow

```
Staff "Ask signature" dabata hai
        │
        ├─► Chat me naya message  (kind = "SIGNATURE", from_you = false)   ← card dikhao
        ├─► Push notification     (type = "TICKET_SIGNATURE")
        └─► Realtime events       (message.created, ticket.updated change="signature")
        │
User card / push par tap karta hai
        │
        ▼
Signature page  ──►  GET  /tickets/{id}/signature-request   (can_sign ?)
        │
        ├─ Sign   ──►  POST /tickets/{id}/signature-request/sign      (PNG)
        │                 └─► Chat me naya message (kind="SIGNATURE", from_you=true, attachments=[PNG])
        └─ Decline ─►  POST /tickets/{id}/signature-request/decline   ({reason})
```

### Ye 4 cheezein app me proper honi chahiye

1. **Request chat me aaye.** Staff signature maange to chat me `kind == "SIGNATURE"` (`from_you == false`) ka message aata hai. App ise **tappable card** dikhaye.
2. **Card par tap → signature page.** Page par canvas ho, aur wahin se submit ho (`POST .../signature-request/sign`).
3. **Submit hone par chat me dikhe.** Server chat me user ka `kind == "SIGNATURE"` (`from_you == true`) message banata hai, jisme signed PNG `attachments[0]` me hoti hai. App use chat me image ki tarah dikhaye.
4. **Requester signature box.** Web par ticket detail ke "Requester signature" box me wahi signed PNG, signer ka naam aur time dikhta hai. Mobile par agar ticket detail screen hai to wahan bhi `signature_request` (status, `signer_name`, `responded_at`, `signature_url`) se "Signed" box dikhao, bas chat hi kaafi nahi.

Signature wale messages **delete nahi ho sakte** (neeche section 5 dekho). Un par Delete / long-press delete option mat dikhao.

---

## 2. Kya dikhana hai (screens)

### 2.1 Chat me signature card (staff ka message)

Condition: `message.kind == "SIGNATURE"` **aur** `message.from_you == false`.

| Element | Value |
|---|---|
| Icon | ✍️ / pen icon |
| Title | "Signature needed" |
| Text | `message.body` ("Please sign to confirm that your problem is solved.") |
| Button | **"Sign now"** |
| Time | `message.created_at` |

Button ka state: card dikhate waqt `GET signature-request` ka `data` use karo (section 3.1).

| `data.status` | Card kaisa dikhe |
|---|---|
| `PENDING` (`can_sign = true`) | "Sign now" button chalu |
| `SIGNED` | Button hatao, "Signed ✔" dikhao |
| `DECLINED` | "You declined to sign" |
| `CANCELLED` | "Request cancelled" |

> Note: card me request ka id nahi hota, isliye har card **latest** request ka state dikhata hai.
> Agar kabhi dobara signature maanga gaya to purane cards bhi latest ka state dikhayenge. Ye theek hai, kyunki ek waqt par ek hi request chalti hai.

### 2.2 Chat me signed signature (user ka apna message)

Condition: `message.kind == "SIGNATURE"` **aur** `message.from_you == true`.

- Title: "You signed" (body = "Signed")
- `message.attachments[0]` ek PNG hai. Use image ki tarah dikhao (white background par).
- Image URL: `attachments[0].url` (neeche section 3.5).

### 2.3 Signature page (full screen)

```
┌──────────────────────────────────┐
│ ←  Sign ticket TKT-0012          │
├──────────────────────────────────┤
│ Please sign to confirm that your │
│ problem is solved.               │
│                                  │
│ ┌──────────────────────────────┐ │
│ │                              │ │
│ │     (signature canvas)       │ │
│ │                              │ │
│ └──────────────────────────────┘ │
│            [ Clear ]             │
│                                  │
│ [ Send signature ]   (primary)   │
│ [ I don't want to sign ]  (link) │
└──────────────────────────────────┘
```

- **Canvas**: finger se draw. Khali canvas par "Send signature" disabled rakho.
- **Clear**: canvas saaf kare.
- **Send signature**: PNG export karke upload (section 3.2). Upload ke dauraan button par loader, double tap block.
- **I don't want to sign**: ek chhota dialog kholo jisme optional reason ka text box ho (max 500 characters), phir decline API.
- Success par page band karke chat par wapas jao. Naya signed message chat me dikhega.

Page kholte hi `GET signature-request` call karo. Agar `can_sign == false` ho (staff ne cancel kar diya ya pehle hi sign ho gaya), to canvas mat dikhao. Message dikhao: "This request is no longer active".

---

## 3. APIs

### 3.1 Request ka state

`GET /tickets/{ticket_id}/signature-request`

```json
{
  "status": "success",
  "code": 200,
  "message": "Signature request fetched successfully",
  "data": {
    "id": "6d0c...",
    "status": "PENDING",
    "requested_at": "2026-12-05T11:20:00",
    "responded_at": null,
    "signer_name": null,
    "declined_reason": null,
    "can_sign": true,
    "signature_url": null
  }
}
```

- `data` **null** hoga agar support ne kabhi signature nahi maanga.
- `status`: `PENDING` · `SIGNED` · `DECLINED` · `CANCELLED`.
- Signing screen tab dikhao jab `can_sign == true`.
- Ticket detail API (`GET /tickets/{id}`) me bhi isi shape ka `signature_request` aata hai, to ticket kholte hi state mil jaata hai.

### 3.2 Signature bhejna

`POST /tickets/{ticket_id}/signature-request/sign` · `multipart/form-data`

| Field | Type | Rule |
|---|---|---|
| `file` | PNG file | sirf PNG, **1 MB se chhoti**, asli PNG content |

Example (curl):

```bash
curl -X POST "$BASE/api/v1/support/tickets/$TICKET_ID/signature-request/sign" \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@signature.png;type=image/png"
```

Success: `200`, `data` me wahi shape jo 3.1 me hai, par `status = "SIGNED"`, `signature_url` bhara hua.

### 3.3 Sign karne se mana karna

`POST /tickets/{ticket_id}/signature-request/decline` · JSON

```json
{ "reason": "I will sign later" }
```

`reason` optional hai, max 500 characters. Success par `status = "DECLINED"`.
Decline ke baad staff dobara signature maang sakta hai.

### 3.4 Chat messages

`GET /tickets/{ticket_id}/messages` — signature ke messages is list me normal messages ke saath aate hain.

```json
{
  "id": 412,
  "kind": "SIGNATURE",
  "body": "Please sign to confirm that your problem is solved.",
  "from_you": false,
  "sender_label": "Support team",
  "created_at": "2026-12-05T11:20:00",
  "is_deleted": false,
  "attachments": []
}
```

Signed hone ke baad:

```json
{
  "id": 415,
  "kind": "SIGNATURE",
  "body": "Signed",
  "from_you": true,
  "sender_label": "You",
  "attachments": [
    { "id": "a1f...", "file_name": "signature.png", "mime_type": "image/png",
      "size_bytes": 18234, "url": "/api/v1/support/attachments/a1f..." }
  ]
}
```

### 3.5 PNG dikhana / download

`GET /api/v1/support/attachments/{attachment_id}` — **Authorization header zaruri** hai (public link nahi hai).
Image library me header pass karo, jaise Flutter me `Image.network(url, headers: {...})`.

---

## 4. Push aur realtime

### Push notification

| Field | Value |
|---|---|
| `type` | `TICKET_SIGNATURE` |
| `title` | "TKT-0012: your signature is needed" |
| `body` | "Please sign to confirm that your problem is solved." |
| `reference_id` | `ticket_id` |
| `data.ticket_no` | ticket number |

- Ye push app khula hone par bhi aata hai (jaan-boojh kar, kyunki jawab chahiye).
- Tap par seedha **signature page** kholo: `reference_id` se ticket id lo, `GET signature-request` karo, `can_sign` true ho to canvas dikhao.

### Realtime events (ticket socket)

| Event | Kab | App kya kare |
|---|---|---|
| `message.created` | Staff ne maanga / user ne sign kiya | Naya message fetch karke chat me jodo (`GET messages?after_id=...`) |
| `ticket.updated` jisme `data.change == "signature"` | Request ka status badla (maanga, cancel, signed, declined). `data.signature` me naya status | `GET signature-request` dobara call karo; card ka state badlo; signing page khula ho aur `can_sign` false ho gaya ho to band karo |

---

## 5. Errors

| HTTP | Code | Matlab | App me kya dikhaye |
|---|---|---|---|
| 404 | `SUPPORT_SIGNATURE_REQUEST_NOT_FOUND` | Koi request pending nahi (cancel ho gayi ya pehle hi sign) | "This request is no longer active" aur page band |
| 404 | ticket not found | Ticket is user ka nahi | Generic error |
| 422 | validation | PNG nahi hai / 1 MB se badi / khali file | Message dikhao, canvas ko chhota karke dobara bhejne do |
| 409 | `SUPPORT_TICKET_CLOSED` | Ticket close ho chuka hai | "Ticket is closed" |
| 409 | `SUPPORT_MESSAGE_NOT_DELETABLE` | `SIGNATURE` kind ke message ko delete karne ki koshish | Delete option hi mat dikhao; aaye to "This message cannot be deleted" |

---

## 6. Developer checklist

- [ ] Chat me `kind == "SIGNATURE"` ke liye alag card UI (staff wala + user wala)
- [ ] `SIGNATURE` messages par Delete / long-press delete na dikhao (server bhi 409 deta hai)
- [ ] Ticket detail me "Signed" box (signed PNG, `signer_name`, `responded_at`) dikhao
- [ ] Card tap → signature page
- [ ] Signature canvas (Flutter: `signature` package · React Native: `react-native-signature-canvas`)
- [ ] Canvas → PNG export, **1 MB se kam** (600×300 px kaafi hai)
- [ ] Multipart upload, field naam `file`
- [ ] Decline dialog (optional reason)
- [ ] Push type `TICKET_SIGNATURE` par tap → signature page
- [ ] `ticket.updated` (`change == "signature"`) par request dobara fetch
- [ ] Signed PNG dikhane ke liye auth header ke saath image load
- [ ] Pending ke dauraan double submit block, loader dikhao
- [ ] Jo app purana version ho aur `SIGNATURE` kind na jaanta ho, wo ise normal text bubble dikhayega (crash nahi hona chahiye; unknown `kind` par fallback rakho)

## 7. Rules jo server lagata hai

- Signature sirf tab maangi ja sakti hai jab ticket `IN_PROGRESS` ya `RESOLVED` ho.
- Ek waqt par ek hi pending request. `SIGNED` hone ke baad dobara nahi maangi ja sakti.
- `DECLINED` ya `CANCELLED` ke baad staff phir maang sakta hai.
- Sirf us ticket ka requester sign ya decline kar sakta hai. Closed ticket par sign nahi hota.
