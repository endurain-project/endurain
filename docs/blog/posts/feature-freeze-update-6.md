---
draft: false
date: 2026-12-24
authors:
  - joaovitoriasilva
categories:
  - Project update
  - Maintenance
---

# Feature freeze update 6

This is the sixth and final update on feature-freeze progress. Before I start, have you already subscribed to Endurain's [newsletter](#newsletter), powered by [Keila](https://keila.io)? If not, you can subscribe at the end of this blog post.

Today is the 24th of December and I would like to wish everyone a fantastic Christmas, New Year's Eve and a great 2027!

The feature freeze has finally come to an end, and the foundation is set for future work. Feedback has been really great, no issues with migrations despite the amount of changes in the background, Endurain should feel faster and more reliable, you should be able to do stuff while things happen in the background, and some pretty nasty bugs and security issues were tackled along the way.

Do you have a cool photo you would like to have featured on Endurain's login page for a release? You can submit it now via an issue.

I think that in the next version Endurain will switch to CalVer, so the next release will be 2027-01-0. What do you think?

Some details below.

<!-- more -->

## Server and frontend

Now that we are past the feature freeze, some cool things are being worked on at the moment:

- Likes and comments on activities (v0.22);
- Heatmap! (v0.22);
- You can now import .gpx or .tcx files without GPS points (v0.22);
- Manual activity creation;
- A global map of where you have worked out, thanks [@amof](https://github.com/amof);
- Crop profile and login pictures on upload and save them as webp to save space;
- Compress activity files to save space;
- Enhancements to Strava and Garmin takeout;
- Allow multiple gears per activity;
- Training thresholds, zones and load, thanks [emon-apps](https://github.com/emon-apps)
- Link Garmin Connect with a personal API key;
- And many more.

## Mobile app

The mobile app is out there in the wild, already being used by many Endurain users (I think around 600 across Android and iOS)! Feels kinda unreal to me. The app functions well and does what it states, since the last update some things were added, like:

- Proper watch support;
- Lap support;
- Start cooldown and auto-pause;
- Audio announcements;
- Stats-only view, without the map;
- Improvements to activity sync from Health and now you can import every activity with the work done on the server side.

Next I plan on squashing some bugs, improving the overall experience of what the app currently does, and allowing uploads to Endurain to have a source type, like Endurain mobile app, Gadgetbridge, whatever, but that needs work on the server and here. Then I'll start on importing and viewing health data, like steps, weight. After that, I'll start bringing other Endurain logic to it so the app becomes a unified native experience for Endurain.

I am still working on bringing it to the "normal" Apple App Store, and the latest updates are not getting to the Google Play Store because of some approval issues. Bear with me on this one.

The app repo is available [here](https://github.com/endurain-project/endurain-flutter), BTW.

## Endurain merch

I am exploring the launch of official Endurain gear and merchandise to help promote and support the project. I have not defined anything yet, but I would like your feedback. You can share it through this [form](https://forms.office.com/r/VHxLtdkMVj).

## New logo

Endurain will have a new logo, still not sure when it will be available, but I think it looks really cool. Expect news soon.

## Donations

It's that time of the year again with domain and VPS renewals. Endurain will move its translations to Crowdin again, since I can't understand how Weblate works no matter how many times I try, but that will have a cost since Endurain is wayyyy past the free tier. If you can help, I'd appreciate it.

## Thank you note

Thank you to everyone who uses, tests, reports issues, translates, sponsors, or contributes to Endurain.

## Newsletter

--8<-- "_snippets/newsletter.html"
