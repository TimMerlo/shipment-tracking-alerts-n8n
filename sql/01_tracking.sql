-- Shipment Tracking Alerts: tables + demo shipments (all data is fictional).
-- Run once in the Supabase SQL Editor. Running it again resets the demo.

drop table if exists public.tracking_alerts;
drop table if exists public.tracked_shipments;

-- Shipments we watch. The workflow reads the open ones and updates status, last event and ETA.
create table public.tracked_shipments (
  awb               text primary key,            -- air waybill number, e.g. 999-48100124
  customer_ref      text,
  origin            text not null,               -- IATA airport codes
  destination       text not null,
  pieces            int,
  weight_kg         numeric,
  promised_delivery timestamptz not null,        -- what we promised the customer
  status            text default 'booked',       -- last status code from the carrier
  last_event_at     timestamptz,
  last_location     text,
  carrier_eta       timestamptz,
  closed            boolean default false,       -- true after delivery: no more checks
  last_checked_at   timestamptz
);

-- Every alert is stored once. The unique key stops the same alert being sent again on the next run.
create table public.tracking_alerts (
  id          bigint generated always as identity primary key,
  created_at  timestamptz default now(),
  awb         text not null references public.tracked_shipments(awb) on delete cascade,
  alert_type  text not null,     -- exception | delay | no_movement | not_found | delivered
  alert_key   text not null,     -- what makes this alert unique (event code + place, new ETA day, ...)
  severity    text not null,     -- critical | warning | info
  message     text not null,
  unique (awb, alert_type, alert_key)
);

alter table public.tracked_shipments enable row level security;        -- no public access; n8n uses the service key
alter table public.tracking_alerts enable row level security;

-- Demo shipments. Promised dates are relative to now(), so the demo works on any day.
insert into public.tracked_shipments (awb, customer_ref, origin, destination, pieces, weight_kg, promised_delivery) values
  ('999-48100124', 'CDA-EXP-2401', 'GYD', 'FRA', 2,  48.5, now() + interval '2 days'),   -- on time: no alert
  ('999-48100231', 'CDA-EXP-2402', 'GYD', 'DXB', 1,  12.0, now() + interval '1 day'),    -- delivered
  ('999-48100345', 'CDA-EXP-2403', 'GYD', 'LHR', 4, 210.0, now() + interval '1 day'),    -- held by customs
  ('999-48100452', 'CDA-EXP-2404', 'GYD', 'FRA', 3,  95.0, now() + interval '1 day'),    -- offloaded, arrives late
  ('999-48100566', 'CDA-EXP-2405', 'GYD', 'CDG', 1,  22.0, now() + interval '1 day'),    -- no movement for 30 h
  ('999-48100603', 'CDA-EXP-2406', 'GYD', 'AMS', 3,  64.0, now() + interval '2 days'),   -- damaged on arrival
  ('999-48100710', 'CDA-EXP-2407', 'GYD', 'IST', 1,   8.0, now() + interval '2 days');   -- unknown to the carrier (typo?)
