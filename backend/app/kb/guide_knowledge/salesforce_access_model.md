Salesforce access requests: choosing the mechanism and the procedure.
Edit this file to change the guidance the guide writer follows. Keep it factual.

1. Field-level access (e.g. "let X edit the Rating field on Account", "Grant Account Rating Edit Access"):
   - The field permission is stored on the user's PROFILE (and optionally on permission sets). "Account Rating Edit" is a description of the request, NOT the name of a permission set.
   - Procedure on the profile: Setup -> Users -> find the user and note their Profile -> Setup -> Profiles -> open that profile -> Object Settings -> choose the object (e.g. Account) -> Edit -> under Field Permissions tick Edit for the field (Read is ticked automatically) -> Save.
   - The profile also needs Read and Edit on the object itself (Object Permissions), otherwise the user still cannot edit records.
   - A profile change affects EVERY user on that profile. Always include a step to check how many users share the profile (profile page -> Assigned Users). If the ticket says other users must not be affected, say to stop and ask the administrator about an alternative (a permission set that grants the field, assigned to just this user) when others share the profile.
   - Read-only requests: tick Read only.
2. Permission set assignment (ticket names an existing permission set): Setup -> Users -> user -> Permission Set Assignments -> Edit Assignments -> add -> Save. Check it is not already assigned. Never create a permission set unless the ticket explicitly asks for a new one.
3. Object-level access (create/read/edit/delete on a whole object): Profile or permission set -> Object Settings -> object -> Edit -> Object Permissions.
4. Profile or role change for a user: Setup -> Users -> user -> Edit -> change Profile or Role -> Save. Mention that this changes all of the user's access.
5. Always: get approval first, confirm the user is active, verify the result afterwards, then comment on the ticket and close it.
