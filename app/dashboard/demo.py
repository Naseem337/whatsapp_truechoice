"""Kerala-style demo data for the dashboard: salesmen in the four showrooms and a dozen sample leads.

Used by scripts/seed_demo.py (a real database) and by the Vercel showcase (api/index.py, a throwaway one).
It only writes dashboard records (customers, chats, ratings, activity). It never creates an alert lead or consent,
so nothing is ever sent to these numbers. The numbers are all +91 90000 00xxx.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.dashboard.auth import hash_pin
from app.storage.models import Enquiry, LeadActivity, Message, Rating, StaffUser
from app.storage.repository import Repository

TEAM = [
    ("rashid", "Rashid Ali", "Makkaraparamba"),
    ("sreejith", "Sreejith Nair", "Panangangara"),
    ("fathima", "Fathima Shereen", "Pattambi"),
    ("jibin", "Jibin Thomas", "Cochin"),
]

# phone, name, temp, reason, stage, showroom, minutes ago, wants, budget, follow-up days (None/neg), first message, reply
LEADS = [
    ("+919000000101", "Muhammed Shafi", "hot", "Wants to talk to a salesman", "new", "Makkaraparamba", 6,
     "Toyota Innova Crysta, diesel", 1800000, None, "Crysta undo? Nale vannu kaanan pattumo?",
     "Undaallo sir, 2018 Crysta 2.4 GX diesel, 62,000 km. Nale showroom-il vannu kaanam, Salesman ningale vilikkum."),
    ("+919000000102", "Anjali Menon", "hot", "Asked for a visit, test drive or call back", "contacted", "Cochin", 42,
     "Maruti Swift VXi, automatic", 650000, 0, "Swift automatic test drive venam, Kochiyil aano?",
     "Cochin showroom-il Swift AMT ondu sir. Test drive book cheyyaam, Jibin ningale vilikkum."),
    ("+919000000103", "Abdul Rahman K", "warm", "Interested, but not now", "follow_up", "Pattambi", 190,
     "Hyundai Creta, diesel", 1400000, -2, "Creta ethra aavum? Ippo alla, Onam kazhinju edukkam.",
     "Sure sir, Creta 2019 diesel 9.45 lakh-il unde. Ningal ready aakumbol parayoo."),
    ("+919000000104", "Remya Krishnan", "warm", "Asked about a specific car or EMI", "new", "Panangangara", 320,
     "Maruti Baleno, petrol", 700000, 1, "Baleno EMI ethra varum?",
     "Baleno-yude EMI indicative aayi maasam ₹11,000-12,000 varum, down payment anusarichu."),
    ("+919000000105", "Sajeer Babu", "hot", "Needs a car now", "visit_booked", "Makkaraparamba", 75,
     "Mahindra XUV500, diesel", 1500000, 0, "Njan innu thanne edukkaan thayyaar aanu, XUV500 undo?",
     "Undu sir, 2017 XUV500 W8. Innu vaikittu 5 maniyk varumo? Showroom-il kaanikkaam."),
    ("+919000000106", "Divya Prakash", "cold", "Enquiry", "new", "Panangangara", 1500,
     "Maruti Alto 800", 300000, None, "Alto undo?", "Alto 800 2016 model 2.35 lakh-il undu sir. Venel details ayakkaam."),
    ("+919000000107", "Basheer Vengara", "warm", "Wants an alert when a matching car arrives", "contacted", "Makkaraparamba",
     2900, "Hyundai i20, petrol", 800000, 3, "i20 sportz kittiyaal ariyikkamo?", "Pinne arinjaal ariyikkaam sir."),
    ("+919000000108", "Lakshmi Pillai", "cold", "Enquiry", "new", "Cochin", 4300, "Tata Nexon, diesel", 1100000, None,
     "Nexon price?", "Nexon 2020 diesel 9.9 lakh-il undu sir."),
    ("+919000000109", "Noufal Chemmad", "hot", "Wants to talk to a salesman", "contacted", "Makkaraparamba", 130,
     "Maruti Ertiga, diesel", 1000000, 0, "Ertiga 7 seater venam, family-ku. Salesman vilikkamo?",
     "Ningalude number kitti sir, Rashid ningale 10 minute-il vilikkum."),
    ("+919000000110", "Suresh Kumar", "warm", "Interested, but not now", "follow_up", "Pattambi", 8600,
     "Maruti Brezza, petrol", 900000, 5, "Brezza nokkunnu, May month-il edukkum.", "Ok sir, athu vare available aayirikkum."),
    ("+919000000111", "Shamna Basheer", "warm", "Asked about a specific car or EMI", "sold", "Pattambi", 15000,
     "Honda City, petrol", 850000, None, "City 2017 EMI ethra?", "Congratulations on the purchase, sir!"),
    ("+919000000112", "Vineeth Nambiar", "cold", "Enquiry", "lost", "Cochin", 20000, "BMW 3 Series", 2500000, None,
     "BMW undo?", "Ippo BMW stock-il illa sir."),
]



def seed_demo(repo: Repository, client_id: str, pin: str, now: datetime) -> tuple[int, int]:
    for username, name, room in TEAM:
        repo.save_staff(StaffUser(client_id, username, name, now, pin_hash=hash_pin(pin), showroom=room))
    for phone, name, temp, reason, stage, room, mins, want, budget, follow, ask, answer in LEADS:
        when = now - timedelta(minutes=mins)
        repo.get_or_create_customer(client_id, phone, when)
        customer = repo.get_customer(client_id, phone)
        customer.name, customer.last_inbound_at, customer.language = name, when, "manglish"
        repo.save_customer(customer)
        repo.create_enquiry(Enquiry(client_id, phone, when, name=name, interest=want, budget=budget))
        repo.add_message(Message(client_id, phone, "in", ask, when))
        repo.add_message(Message(client_id, phone, "out", answer, when + timedelta(seconds=25)))
        repo.save_rating(Rating(client_id, phone, when, temp, reason, "auto", room, when, stage=stage,
                                follow_up_at=(now + timedelta(days=follow)) if follow is not None else None))
        repo.add_activity(LeadActivity(client_id, phone, "note", "bot", when, f"New lead from WhatsApp: {want}"))
    return len(TEAM), len(LEADS)
