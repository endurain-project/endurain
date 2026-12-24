---
draft: false
date: 2026-11-24
authors:
  - joaovitoriasilva
categories:
  - Project update
  - Maintenance
---

# Feature freeze update 5

This is the fifth update on feature-freeze progress. Before I start, have you already subscribed to Endurain's [newsletter](#newsletter), powered by [Keila](https://keila.io)? If not, you can subscribe at the end of this blog post.

This month the release came one week later than what I intended, but well at least nobody reported any issues yet, so maybe it was worth it.

You are probably thinking "Enough of this feature freeze boring stuff! I want MORE features! Give me a heatmap, PRs, cool stuff!". Well if everything goes well, the next release, v0.22.0, will be the last of the feature freeze.

Do you have a cool photo you would like to have featured on Endurain's login page for a release? You can submit it now via an issue.

<!-- more -->

# Mobile app

Later last week I release v0.11.0 of the app that brought support for the new version of Endurain's server. However since both of them were tagged as beta, but only TestFlight and Google Play Beta existed, people started to get the app updated while still on v0.20.2, which broke the login and upload from the app.

That was a clear learning from me that despite everything being label as beta and etc, not everyone pays attention, so for Android this is already done, both beta and production channels are up. For iOS I will work on bringing the app to the "regular" store while maintaining the TestFlight for beta and early feedback.

If you were one of the users I impacted, I am sorry.

# v0.21.0 release

v0.20.0 delivered the main work and this release revamped the backend to new architecture. Also some other things were done, like:

- **Revamped backend and API.**
- **First-run onboarding instead of `admin`/`admin`.** A new installation no longer creates a default account. Until an account exists, the server log prints a one-time setup token (valid 24 hours), and the onboarding page creates the first administrator with it and offers MFA setup.
- **Security notifications.** Users are told, in the app and by email when mail is configured, about new-device sign-ins, password, email, MFA and sign-in method changes, backup-code use, refresh-token reuse, and role and deletion changes.
- **Step-up for sensitive actions.** Changing the password, email, username, MFA or API keys, exporting your data, and administrator actions on users, identity providers and security server settings ask for your password (or MFA code) again. If SSO is in place I will be redirected there to authenticate again.
- **Known devices and session control.** *Settings > Security* lists your known devices and lets you forget one device and its sessions, every other device, or all of them, and sign out everywhere at once. Forgetting a device signs it out.
- **Stronger sign-in protection.** Lockout is keyed per client and per account, so nobody can lock a known user out just by knowing the username.
- **Password rules follow NIST SP 800-63B-4.**
- **Administrator invitations.** An administrator can invite a new user by email, who then chooses their own password.
- **Required MFA.** An administrator can require MFA of administrators or of everyone. An account without MFA can still sign in, but must enrol before it can do anything else.
- **Server settings in the admin UI.** Email, sessions, reverse geocoding and data retention are now edited in *Settings > Server*, and administrators get a server logs viewer.
- **UUID ids everywhere.** Every resource id (users, activities and their children, gear, health records, notifications, goals, devices, identity providers, sessions, API keys, jobs and tokens) is now a UUID, so ids no longer reveal how many records exist or let anyone guess the next one.
- And a loooot more.
- In the end, it should feel faster.

# Endurain merch

I am exploring the launch of official Endurain gear and merchandise to help promote and support the project. I have not defined anything yet, but I would like your feedback. You can share it through this [form](https://forms.office.com/r/VHxLtdkMVj).

# Thank you note

Thank you to everyone who uses, tests, reports issues, translates, sponsors, or contributes to Endurain.

## Newsletter

--8<-- "_snippets/newsletter.html"