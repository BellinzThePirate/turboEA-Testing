# Change Requests

A **change request** asks for fields or lifecycle dates of a card to be updated, like a ticket. Use it when you know a value is wrong or out of date but someone else should make, or approve, the change. Change requests have their own page, **Change Requests** in the top menu, and their own tab on every card.

## Raising a request

Click **New change request** on the Change Requests page, or **Request change** on a card's **Change Requests** tab (the card is then already filled in):

1. Pick the **card type** and the **card**. You can raise a request on any card you can see.
2. Pick the **fields to change**. Each one shows the card's current value beside an editor for the value you propose. The list also offers the card's **lifecycle dates** (Plan, Phase In, Active, Phase Out, End of Life); leave a date empty to ask for it to be cleared. Read-only and calculated fields are not offered, nor fields your administrator keeps out of change requests (the **TIME Model** by default).
3. Write the **reason**.
4. Choose whom to **assign** it to and, optionally, a **due date**, then click **Send request**. The list offers only the people who manage change requests (see [Who can do what](#who-can-do-what)). You can also leave the request unassigned for one of them to pick up.

The values are checked the way the card editor checks them (a select option must exist, a URL must be valid), so a request that could never be applied is refused straight away. Asking for a change to a cost field needs permission to see costs.

## The Change Requests page

The page has three tabs:

| Tab | Shows |
|-----|-------|
| **Assigned to me** | Requests you are asked to handle |
| **Requested by me** | Requests you raised |
| **All** | Every request, for people who manage change requests |

Above the list, **Active** shows open and in-progress requests, **Closed** shows resolved and rejected ones, and **All statuses** shows both. The search box filters by reason, card, requester and assignee. A request past its due date shows its date in red.

A link from a notification opens the page with that request pinned above the list.

The **Change Requests** entry in the top menu shows a dot while active requests are assigned to you.

## Working a request

Each request shows a table of every field's value when the request was raised and the proposed value. A request moves through these statuses:

| Status | Meaning |
|--------|---------|
| **Open** | Raised, not yet picked up |
| **In progress** | The assignee clicked **Start** |
| **Resolved** | The assignee clicked **Resolve**: the proposed values were written to the card |
| **Rejected** | The assignee clicked **Reject** and gave a reason; the card was not changed |

- **Resolve** writes the proposed values to the card exactly as editing the card would: they are validated again, recorded in the card's **History**, and an approved card goes back to *Broken* as usual. Resolving needs edit rights on the card.
- **Reject** needs a reason, which the requester sees on the request.
- The assignee is notified when a request is assigned to them (*Change Request Assigned* in your notification preferences), and the requester when it is resolved or rejected (*Change Request Resolved or Rejected*).
- The requester can **Withdraw** a request while it is still open or in progress.

## Who can do what

| Action | Who |
|--------|-----|
| Raise a request | Anyone who can see the card |
| See a card's requests | Anyone who can see the card, on its **Change Requests** tab |
| Be assigned a request | People whose role grants **change_requests.manage** and can edit the inventory (administrators always) |
| Start, resolve or reject | The assignee, or anyone whose role grants **change_requests.manage** |
| Change the reason | The requester, while the request is active |
| Withdraw | The requester, while the request is active |
| Delete any request, and see the **All** tab | Anyone whose role grants **change_requests.manage** |

Administrators grant **change_requests.manage** to other roles under **Admin → Users & Roles → Roles**, in the *Change Requests* group.

Change requests cover a card's own fields and its lifecycle dates. Relations and stakeholders are changed on the card itself.
