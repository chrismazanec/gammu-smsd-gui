"""Create a test gammu-smsd SQLite database for local development."""
import sqlite3
import os

DB_PATH = "test_smsd.db"

if os.path.exists(DB_PATH):
    os.remove(DB_PATH)

conn = sqlite3.connect(DB_PATH)
c = conn.cursor()

c.executescript("""
CREATE TABLE inbox (
    UpdatedInDB TEXT DEFAULT (datetime('now')),
    ReceivingDateTime TEXT NOT NULL DEFAULT (datetime('now')),
    Text TEXT NOT NULL DEFAULT '',
    SenderNumber TEXT NOT NULL DEFAULT '',
    Coding TEXT NOT NULL DEFAULT 'Default_No_Compression',
    UDH TEXT NOT NULL DEFAULT '',
    SMSCNumber TEXT NOT NULL DEFAULT '',
    Class INTEGER NOT NULL DEFAULT -1,
    TextDecoded TEXT NOT NULL DEFAULT '',
    ID INTEGER PRIMARY KEY AUTOINCREMENT,
    RecipientID TEXT NOT NULL DEFAULT '',
    Processed TEXT NOT NULL DEFAULT 'false'
);

CREATE TABLE outbox (
    UpdatedInDB TEXT DEFAULT (datetime('now')),
    InsertIntoDB TEXT DEFAULT (datetime('now')),
    SendingDateTime TEXT DEFAULT (datetime('now')),
    SendBefore TEXT NOT NULL DEFAULT '23:59:59',
    SendAfter TEXT NOT NULL DEFAULT '00:00:00',
    Text TEXT DEFAULT NULL,
    DestinationNumber TEXT NOT NULL DEFAULT '',
    Coding TEXT NOT NULL DEFAULT 'Default_No_Compression',
    UDH TEXT DEFAULT NULL,
    Class INTEGER NOT NULL DEFAULT -1,
    TextDecoded TEXT NOT NULL DEFAULT '',
    ID INTEGER PRIMARY KEY AUTOINCREMENT,
    MultiPart TEXT NOT NULL DEFAULT 'false',
    RelativeValidity INTEGER NOT NULL DEFAULT -1,
    SenderID TEXT DEFAULT NULL,
    SendingTimeOut TEXT DEFAULT (datetime('now')),
    DeliveryReport TEXT NOT NULL DEFAULT 'default',
    CreatorID TEXT NOT NULL DEFAULT ''
);

CREATE TABLE outbox_multipart (
    Text TEXT,
    Coding TEXT NOT NULL DEFAULT 'Default_No_Compression',
    UDH TEXT,
    Class INTEGER DEFAULT '-1',
    TextDecoded TEXT DEFAULT NULL,
    ID INTEGER,
    SequencePosition INTEGER NOT NULL DEFAULT '1',
    Status TEXT NOT NULL DEFAULT 'Reserved',
    StatusCode INTEGER NOT NULL DEFAULT '-1',
    PRIMARY KEY (ID, SequencePosition)
);

CREATE TABLE sentitems (
    UpdatedInDB TEXT DEFAULT (datetime('now')),
    InsertIntoDB TEXT DEFAULT (datetime('now')),
    SendingDateTime TEXT NOT NULL DEFAULT (datetime('now')),
    DeliveryDateTime TEXT DEFAULT NULL,
    Text TEXT NOT NULL DEFAULT '',
    DestinationNumber TEXT NOT NULL DEFAULT '',
    SenderNumber TEXT NOT NULL DEFAULT '',
    Coding TEXT NOT NULL DEFAULT 'Default_No_Compression',
    UDH TEXT NOT NULL DEFAULT '',
    SMSCNumber TEXT NOT NULL DEFAULT '',
    Class INTEGER NOT NULL DEFAULT -1,
    TextDecoded TEXT NOT NULL DEFAULT '',
    ID INTEGER PRIMARY KEY AUTOINCREMENT,
    SenderID TEXT NOT NULL DEFAULT '',
    SequencePosition INTEGER NOT NULL DEFAULT 1,
    Status TEXT NOT NULL DEFAULT 'SendingOK',
    StatusError INTEGER NOT NULL DEFAULT -1,
    TPMR INTEGER NOT NULL DEFAULT -1,
    RelativeValidity INTEGER NOT NULL DEFAULT -1,
    CreatorID TEXT NOT NULL DEFAULT ''
);
""")

# --- Alice (+15551234567) — back and forth, two unread ---
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-16 09:15:00', '+15551234567', 'Hey, are you coming to dinner tonight?', 'true')")
c.execute("INSERT INTO sentitems (SendingDateTime, DestinationNumber, TextDecoded) VALUES ('2026-02-16 09:20:00', '+15551234567', 'Yeah, what time?')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-16 09:45:00', '+15551234567', '7pm at the usual place \U0001f355', 'true')")
c.execute("INSERT INTO sentitems (SendingDateTime, DestinationNumber, TextDecoded) VALUES ('2026-02-16 09:50:00', '+15551234567', 'Perfect, see you there!')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-17 08:00:00', '+15551234567', 'Morning! Did you get home OK last night?', 'false')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-17 08:05:00', '+15551234567', 'Also, you left your jacket \U0001f604', 'false')")

# --- Bob (+15559876543) — unread reply ---
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-15 14:00:00', '+15559876543', 'Hey man, long time no see!', 'true')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-15 14:02:00', '+15559876543', 'Want to grab a beer this weekend?', 'true')")
c.execute("INSERT INTO sentitems (SendingDateTime, DestinationNumber, TextDecoded) VALUES ('2026-02-15 14:30:00', '+15559876543', 'Would love to! Saturday works for me')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-19 10:00:00', '+15559876543', 'Still on for Saturday?', 'false')")

# --- Carol (+15553334444) ---
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-14 10:00:00', '+15553334444', 'Happy Valentine\u2019s Day! \U0001f495', 'true')")
c.execute("INSERT INTO sentitems (SendingDateTime, DestinationNumber, TextDecoded) VALUES ('2026-02-14 10:05:00', '+15553334444', 'Happy Valentine\u2019s Day! \U0001f339')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-14 18:00:00', '+15553334444', 'Dinner was amazing, thank you \u2764\ufe0f', 'true')")
c.execute("INSERT INTO sentitems (SendingDateTime, DestinationNumber, TextDecoded) VALUES ('2026-02-14 18:10:00', '+15553334444', 'Glad you liked it! \U0001f60a')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-19 11:00:00', '+15553334444', 'Are we still on for the movies tonight?', 'false')")

# --- Dave (+15552221111) ---
c.execute("INSERT INTO sentitems (SendingDateTime, DestinationNumber, TextDecoded) VALUES ('2026-02-17 16:00:00', '+15552221111', 'Hey Dave, can you send me that recipe?')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-17 16:30:00', '+15552221111', '500g flour, 3 eggs, pinch of salt. Mix and fry \U0001f604', 'true')")
c.execute("INSERT INTO sentitems (SendingDateTime, DestinationNumber, TextDecoded) VALUES ('2026-02-17 16:35:00', '+15552221111', 'Haha thanks, very helpful \U0001f644')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-17 16:36:00', '+15552221111', 'You\u2019re welcome \U0001f602', 'true')")

# --- 2FA / no contact (+15550001111) ---
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-18 12:00:00', '+15550001111', 'Your verification code is 847291. Valid for 5 minutes.', 'true')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-19 09:30:00', '+15550001111', 'Your verification code is 334872. Valid for 5 minutes.', 'false')")

# --- Delivery / no contact (+15557778888) ---
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-18 14:22:00', '+15557778888', 'Your package has been delivered. Tracking: 1Z999AA10123456784', 'true')")

# --- Spam samples, to try the spam rules: a sender with a name, a number with
# a link shortener, and a sender with one normal and one spam message ---
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-18 17:00:00', 'WinPrize', 'Gratulujeme! Vyhrali ste 500 EUR. Výhru si prevezmite tu: http://bit.ly/x1', 'false')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-19 07:10:00', '+15556660000', 'Casino bonus: 100 free spins today only https://tinyurl.com/abc', 'false')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-18 08:00:00', 'ShopInfo', 'Your order 4411 is ready for pickup.', 'true')")
c.execute("INSERT INTO inbox (ReceivingDateTime, SenderNumber, TextDecoded, Processed) VALUES ('2026-02-19 08:00:00', 'ShopInfo', 'SALE -50% only this weekend! Reply STOP to unsubscribe.', 'false')")

conn.commit()
conn.close()
print(f"Created {DB_PATH} with sample data")
