import { useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import {
  hospitalityApi,
  type HospitalityAsset,
  type HospitalityBooking,
  type HospitalityContact,
  type HospitalityInquiry,
  type HousekeepingTask,
} from '@/api/hospitality';
import { unpackList } from '@/api/pagination';
import { useToast } from '@/hooks/useToast';
import { Modal } from '@/components/Modal';

type Tab = 'frontdesk' | 'bookings' | 'inquiries' | 'assets' | 'contacts';

function errorDetail(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === 'string' ? detail : fallback;
}

function formatDateTime(value: string | null): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function toIsoLocal(value: string): string {
  return value ? new Date(value).toISOString() : '';
}

export default function Hospitality() {
  const { t } = useTranslation();
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<Tab>('frontdesk');
  const [showBookingForm, setShowBookingForm] = useState(false);
  const [showContactForm, setShowContactForm] = useState(false);
  const [verifyContactTarget, setVerifyContactTarget] = useState<HospitalityContact | null>(null);
  const [checkoutTarget, setCheckoutTarget] = useState<HospitalityBooking | null>(null);
  const [verifyDocType, setVerifyDocType] = useState('');
  const [verifyDocNumber, setVerifyDocNumber] = useState('');
  const [checkoutDamage, setCheckoutDamage] = useState(false);
  const [checkoutNotes, setCheckoutNotes] = useState('');
  const [showAssetForm, setShowAssetForm] = useState(false);
  const [showInquiryForm, setShowInquiryForm] = useState(false);

  const summary = useQuery({
    queryKey: ['hospitality-summary'],
    queryFn: async () => (await hospitalityApi.summary()).data,
  });
  const frontdesk = useQuery({
    queryKey: ['hospitality-frontdesk'],
    queryFn: async () => (await hospitalityApi.frontdesk()).data,
  });
  const contacts = useQuery({
    queryKey: ['hospitality-contacts'],
    queryFn: async () => unpackList((await hospitalityApi.contacts()).data) as HospitalityContact[],
  });
  const assets = useQuery({
    queryKey: ['hospitality-assets'],
    queryFn: async () => unpackList((await hospitalityApi.assets()).data) as HospitalityAsset[],
  });
  const bookings = useQuery({
    queryKey: ['hospitality-bookings'],
    queryFn: async () => unpackList((await hospitalityApi.bookings()).data) as HospitalityBooking[],
  });
  const inquiries = useQuery({
    queryKey: ['hospitality-inquiries'],
    queryFn: async () => unpackList((await hospitalityApi.inquiries()).data) as HospitalityInquiry[],
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['hospitality-summary'] });
    queryClient.invalidateQueries({ queryKey: ['hospitality-frontdesk'] });
    queryClient.invalidateQueries({ queryKey: ['hospitality-contacts'] });
    queryClient.invalidateQueries({ queryKey: ['hospitality-assets'] });
    queryClient.invalidateQueries({ queryKey: ['hospitality-bookings'] });
    queryClient.invalidateQueries({ queryKey: ['hospitality-inquiries'] });
  };

  const onError = (error: unknown) => toast(errorDetail(error, t('hospitality.failed')), 'error');

  const createContact = useMutation({
    mutationFn: (data: { full_name: string; phone: string; email: string }) =>
      hospitalityApi.createContact(data),
    onSuccess: () => {
      setShowContactForm(false);
      refresh();
      toast(t('hospitality.contactSaved'), 'success');
    },
    onError,
  });
  const verifyContact = useMutation({
    mutationFn: ({ id, docType, docNumber }: { id: number; docType: string; docNumber: string }) =>
      hospitalityApi.verifyContact(id, docType, docNumber),
    onSuccess: () => {
      setVerifyContactTarget(null);
      setVerifyDocType('');
      setVerifyDocNumber('');
      refresh();
      toast(t('hospitality.identitySaved'), 'success');
    },
    onError,
  });
  const createAsset = useMutation({
    mutationFn: (data: { name: string; category: string; rate: string; location: string; capacity: number }) =>
      hospitalityApi.createAsset(data),
    onSuccess: () => {
      setShowAssetForm(false);
      refresh();
      toast(t('hospitality.assetSaved'), 'success');
    },
    onError,
  });
  const assetAction = useMutation({
    mutationFn: ({ id, action }: { id: number; action: 'reserve' | 'release' }) =>
      action === 'reserve' ? hospitalityApi.reserveAsset(id) : hospitalityApi.releaseAsset(id),
    onSuccess: () => refresh(),
    onError,
  });
  const createInquiry = useMutation({
    mutationFn: (data: { contact: number; subject: string; channel: string; notes: string }) =>
      hospitalityApi.createInquiry(data),
    onSuccess: () => {
      setShowInquiryForm(false);
      refresh();
      toast(t('hospitality.inquirySaved'), 'success');
    },
    onError,
  });
  const triage = useMutation({
    mutationFn: ({ id, stage }: { id: number; stage: string }) =>
      hospitalityApi.triageInquiry(id, stage),
    onSuccess: () => refresh(),
    onError,
  });
  const createBooking = useMutation({
    mutationFn: hospitalityApi.createBooking,
    onSuccess: () => {
      setShowBookingForm(false);
      refresh();
      toast(t('hospitality.bookingSaved'), 'success');
    },
    onError,
  });
  const bookingAction = useMutation({
    mutationFn: ({ id, action }: { id: number; action: 'confirm' | 'checkin' | 'no-show' | 'cancel' }) =>
      hospitalityApi.bookingAction(id, action),
    onSuccess: () => refresh(),
    onError,
  });
  const checkout = useMutation({
    mutationFn: ({ booking, damage, notes }: { booking: HospitalityBooking; damage: boolean; notes: string }) =>
      hospitalityApi.checkout(booking.id, damage, notes),
    onSuccess: () => {
      setCheckoutTarget(null);
      setCheckoutDamage(false);
      setCheckoutNotes('');
      refresh();
      toast(t('hospitality.checkedOut'), 'success');
    },
    onError,
  });
  const completeTask = useMutation({
    mutationFn: (id: number) => hospitalityApi.completeTask(id),
    onSuccess: () => refresh(),
    onError,
  });

  const openCheckout = (booking: HospitalityBooking) => {
    setCheckoutTarget(booking);
    setCheckoutDamage(false);
    setCheckoutNotes('');
  };

  const openVerify = (contact: HospitalityContact) => {
    setVerifyContactTarget(contact);
    setVerifyDocType(contact.identity_doc_type || '');
    setVerifyDocNumber(contact.identity_doc_number || '');
  };

  const rows = bookings.data ?? [];
  const contactRows = contacts.data ?? [];
  const assetRows = assets.data ?? [];

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-neutral-900">{t('hospitality.title')}</h1>
          <p className="mt-1 text-sm text-neutral-500">{t('hospitality.subtitle')}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={() => setShowContactForm((v) => !v)} className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100">
            {t('hospitality.newContact')}
          </button>
          <button type="button" onClick={() => setShowAssetForm((v) => !v)} className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100">
            {t('hospitality.newAsset')}
          </button>
          <button type="button" onClick={() => setShowInquiryForm((v) => !v)} className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100">
            {t('hospitality.newInquiry')}
          </button>
          <button type="button" onClick={() => setShowBookingForm((v) => !v)} className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800">
            {t('hospitality.newBooking')}
          </button>
        </div>
      </header>

      <section className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        {[
          ['hospitality.kpiAvailable', summary.data?.assets_available],
          ['hospitality.kpiReserved', summary.data?.assets_reserved],
          ['hospitality.kpiOccupied', summary.data?.assets_occupied],
          ['hospitality.kpiMaintenance', summary.data?.assets_maintenance],
          ['hospitality.kpiOccupancy', summary.data != null ? `${summary.data.occupancy_percent}%` : undefined],
          ['hospitality.kpiOpenTasks', summary.data?.open_tasks],
        ].map(([key, value]) => (
          <div key={String(key)} className="rounded border border-neutral-200 bg-white p-3">
            <p className="text-[11px] uppercase tracking-wide text-neutral-500">{t(String(key))}</p>
            <p className="mt-1 text-xl font-semibold text-neutral-900">{value ?? '—'}</p>
          </div>
        ))}
      </section>

      {showContactForm ? (
        <SimpleForm
          title={t('hospitality.newContact')}
          fields={[
            { key: 'full_name', label: t('hospitality.fullName'), required: true },
            { key: 'phone', label: t('hospitality.phone') },
            { key: 'email', label: t('hospitality.email'), type: 'email' },
          ]}
          pending={createContact.isPending}
          onCancel={() => setShowContactForm(false)}
          onSubmit={(values) => createContact.mutate({
            full_name: values.full_name,
            phone: values.phone,
            email: values.email,
          })}
        />
      ) : null}
      {showAssetForm ? (
        <SimpleForm
          title={t('hospitality.newAsset')}
          fields={[
            { key: 'name', label: t('hospitality.assetName'), required: true },
            { key: 'category', label: t('hospitality.category'), options: ['room', 'suite', 'conference', 'av', 'equipment'] },
            { key: 'rate', label: t('hospitality.rate'), type: 'number' },
            { key: 'location', label: t('hospitality.location') },
            { key: 'capacity', label: t('hospitality.capacity'), type: 'number' },
          ]}
          pending={createAsset.isPending}
          onCancel={() => setShowAssetForm(false)}
          onSubmit={(values) => createAsset.mutate({
            name: values.name,
            category: values.category || 'room',
            rate: values.rate || '0',
            location: values.location,
            capacity: Number(values.capacity || 1),
          })}
        />
      ) : null}
      {showInquiryForm ? (
        <SimpleForm
          title={t('hospitality.newInquiry')}
          fields={[
            { key: 'contact', label: t('hospitality.contact'), options: contactRows.map((c) => String(c.id)), labels: contactRows.map((c) => c.full_name), required: true },
            { key: 'subject', label: t('hospitality.subject'), required: true },
            { key: 'channel', label: t('hospitality.channel'), options: ['web', 'phone', 'email', 'walk_in'] },
            { key: 'notes', label: t('hospitality.notes'), multiline: true },
          ]}
          pending={createInquiry.isPending}
          onCancel={() => setShowInquiryForm(false)}
          onSubmit={(values) => createInquiry.mutate({
            contact: Number(values.contact),
            subject: values.subject,
            channel: values.channel || 'web',
            notes: values.notes,
          })}
        />
      ) : null}
      {showBookingForm ? (
        <SimpleForm
          title={t('hospitality.newBooking')}
          fields={[
            { key: 'contact', label: t('hospitality.contact'), options: contactRows.map((c) => String(c.id)), labels: contactRows.map((c) => c.full_name), required: true },
            { key: 'asset', label: t('hospitality.asset'), options: assetRows.map((a) => String(a.id)), labels: assetRows.map((a) => `${a.name} (${a.status})`), required: true },
            { key: 'start', label: t('hospitality.checkinStart'), type: 'datetime-local', required: true },
            { key: 'end', label: t('hospitality.checkoutEnd'), type: 'datetime-local', required: true },
            { key: 'training_session_ref', label: t('hospitality.sessionRef') },
          ]}
          pending={createBooking.isPending}
          onCancel={() => setShowBookingForm(false)}
          onSubmit={(values) => createBooking.mutate({
            contact: Number(values.contact),
            asset: Number(values.asset),
            checkin_window_start: toIsoLocal(values.start),
            checkin_window_end: toIsoLocal(values.end),
            training_session_ref: values.training_session_ref || '',
          })}
        />
      ) : null}

      <div className="flex flex-wrap gap-1 border-b border-neutral-200">
        {(['frontdesk', 'bookings', 'inquiries', 'assets', 'contacts'] as Tab[]).map((key) => (
          <button
            key={key}
            type="button"
            onClick={() => setTab(key)}
            className={`px-3 py-2 text-sm font-medium ${tab === key ? 'border-b-2 border-primary-600 text-primary-700' : 'text-neutral-600 hover:text-neutral-900'}`}
          >
            {t(`hospitality.tabs.${key}`)}
          </button>
        ))}
      </div>

      {tab === 'frontdesk' ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <BoardList title={t('hospitality.arrivals')} empty={t('hospitality.noArrivals')}>
            {(frontdesk.data?.arrivals ?? []).map((booking) => (
              <BookingRow key={booking.id} booking={booking} t={t}>
                <ActionButton label={t('hospitality.checkIn')} onClick={() => bookingAction.mutate({ id: booking.id, action: 'checkin' })} disabled={!booking.identity_verified} />
                <ActionButton label={t('hospitality.noShow')} onClick={() => bookingAction.mutate({ id: booking.id, action: 'no-show' })} />
              </BookingRow>
            ))}
          </BoardList>
          <BoardList title={t('hospitality.inHouse')} empty={t('hospitality.noInHouse')}>
            {(frontdesk.data?.in_house ?? []).map((booking) => (
              <BookingRow key={booking.id} booking={booking} t={t}>
                <ActionButton label={t('hospitality.checkOut')} onClick={() => openCheckout(booking)} />
              </BookingRow>
            ))}
          </BoardList>
          <BoardList title={t('hospitality.departures')} empty={t('hospitality.noDepartures')}>
            {(frontdesk.data?.departures ?? []).map((booking) => (
              <BookingRow key={booking.id} booking={booking} t={t}>
                {booking.stage === 'checked_in' ? (
                  <ActionButton label={t('hospitality.checkOut')} onClick={() => openCheckout(booking)} />
                ) : (
                  <ActionButton label={t('hospitality.checkIn')} onClick={() => bookingAction.mutate({ id: booking.id, action: 'checkin' })} disabled={!booking.identity_verified} />
                )}
              </BookingRow>
            ))}
          </BoardList>
          <BoardList title={t('hospitality.tasks')} empty={t('hospitality.noTasks')}>
            {(frontdesk.data?.open_tasks ?? []).map((task) => (
              <TaskRow key={task.id} task={task} t={t} onComplete={() => completeTask.mutate(task.id)} />
            ))}
          </BoardList>
        </div>
      ) : null}

      {tab === 'bookings' ? (
        <BoardList title={t('hospitality.tabs.bookings')} empty={t('hospitality.noBookings')}>
          {rows.map((booking) => (
            <BookingRow key={booking.id} booking={booking} t={t}>
              {booking.stage === 'pending' ? (
                <ActionButton label={t('hospitality.confirm')} onClick={() => bookingAction.mutate({ id: booking.id, action: 'confirm' })} />
              ) : null}
              {booking.stage === 'confirmed' ? (
                <>
                  <ActionButton label={t('hospitality.checkIn')} onClick={() => bookingAction.mutate({ id: booking.id, action: 'checkin' })} disabled={!booking.identity_verified} />
                  <ActionButton label={t('hospitality.cancel')} onClick={() => bookingAction.mutate({ id: booking.id, action: 'cancel' })} />
                </>
              ) : null}
              {booking.stage === 'checked_in' ? (
                <ActionButton label={t('hospitality.checkOut')} onClick={() => openCheckout(booking)} />
              ) : null}
            </BookingRow>
          ))}
        </BoardList>
      ) : null}

      {tab === 'inquiries' ? (
        <BoardList title={t('hospitality.tabs.inquiries')} empty={t('hospitality.noInquiries')}>
          {(inquiries.data ?? []).map((inquiry) => (
            <InquiryRow
              key={inquiry.id}
              inquiry={inquiry}
              t={t}
              onTriage={(stage) => triage.mutate({ id: inquiry.id, stage })}
            />
          ))}
        </BoardList>
      ) : null}

      {tab === 'assets' ? (
        <BoardList title={t('hospitality.tabs.assets')} empty={t('hospitality.noAssets')}>
          {assetRows.map((asset) => (
            <AssetRow
              key={asset.id}
              asset={asset}
              t={t}
              onReserve={() => assetAction.mutate({ id: asset.id, action: 'reserve' })}
              onRelease={() => assetAction.mutate({ id: asset.id, action: 'release' })}
            />
          ))}
        </BoardList>
      ) : null}

      {tab === 'contacts' ? (
        <BoardList title={t('hospitality.tabs.contacts')} empty={t('hospitality.noContacts')}>
          {contactRows.map((contact) => (
            <ContactRow
              key={contact.id}
              contact={contact}
              t={t}
              onVerify={() => openVerify(contact)}
            />
          ))}
        </BoardList>
      ) : null}

      <Modal open={verifyContactTarget !== null} onClose={() => setVerifyContactTarget(null)} title={t('hospitality.verify')}>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (!verifyContactTarget) return;
            if (!verifyDocType.trim() || !verifyDocNumber.trim()) return;
            verifyContact.mutate({ id: verifyContactTarget.id, docType: verifyDocType, docNumber: verifyDocNumber });
          }}
        >
          <label className="block text-xs text-neutral-600">
            {t('hospitality.docType')}
            <input
              type="text"
              value={verifyDocType}
              onChange={(e) => setVerifyDocType(e.target.value)}
              required
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          <label className="block text-xs text-neutral-600">
            {t('hospitality.docNumber')}
            <input
              type="text"
              value={verifyDocNumber}
              onChange={(e) => setVerifyDocNumber(e.target.value)}
              required
              className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
            />
          </label>
          <div className="flex gap-2">
            <button type="submit" disabled={verifyContact.isPending} className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50">
              {verifyContact.isPending ? t('common.saving') : t('common.save')}
            </button>
            <button type="button" onClick={() => setVerifyContactTarget(null)} className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100">
              {t('common.cancel')}
            </button>
          </div>
        </form>
      </Modal>

      <Modal open={checkoutTarget !== null} onClose={() => setCheckoutTarget(null)} title={t('hospitality.checkOut')}>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (!checkoutTarget) return;
            if (checkoutDamage && !checkoutNotes.trim()) return;
            checkout.mutate({ booking: checkoutTarget, damage: checkoutDamage, notes: checkoutNotes });
          }}
        >
          <label className="flex items-center gap-2 text-xs text-neutral-600">
            <input
              type="checkbox"
              checked={checkoutDamage}
              onChange={(e) => setCheckoutDamage(e.target.checked)}
            />
            {t('hospitality.damagePrompt')}
          </label>
          {checkoutDamage ? (
            <label className="block text-xs text-neutral-600">
              {t('hospitality.damageNotes')}
              <textarea
                value={checkoutNotes}
                onChange={(e) => setCheckoutNotes(e.target.value)}
                required
                rows={3}
                className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
              />
            </label>
          ) : null}
          <div className="flex gap-2">
            <button type="submit" disabled={checkout.isPending} className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50">
              {checkout.isPending ? t('common.saving') : t('common.save')}
            </button>
            <button type="button" onClick={() => setCheckoutTarget(null)} className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100">
              {t('common.cancel')}
            </button>
          </div>
        </form>
      </Modal>

    </div>
  );
}

function ActionButton({ label, onClick, disabled = false }: { label: string; onClick: () => void; disabled?: boolean }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled} className="rounded border border-neutral-300 bg-white px-2 py-1 text-[11px] text-neutral-700 hover:bg-neutral-100 disabled:opacity-40">
      {label}
    </button>
  );
}

function BoardList({ title, empty, children }: { title: string; empty: string; children: ReactNode }) {
  const hasChildren = Array.isArray(children) ? children.length > 0 : Boolean(children);
  return (
    <section className="rounded border border-neutral-200 bg-white p-3">
      <h2 className="text-sm font-semibold text-neutral-900">{title}</h2>
      <div className="mt-2 space-y-2">
        {hasChildren ? children : <p className="text-xs text-neutral-500">{empty}</p>}
      </div>
    </section>
  );
}

function BookingRow({ booking, t, children }: { booking: HospitalityBooking; t: (key: string, opts?: Record<string, unknown>) => string; children?: ReactNode }) {
  return (
    <article className="rounded border border-neutral-100 bg-neutral-50 p-2">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs font-semibold text-neutral-900">
            {booking.contact_name} · {booking.asset_name}
          </p>
          <p className="text-[11px] text-neutral-600">
            {booking.booking_no} · {t(`hospitality.stage.${booking.stage}`)}
          </p>
          <p className="text-[11px] text-neutral-500">
            {formatDateTime(booking.checkin_window_start)} → {formatDateTime(booking.checkin_window_end)}
          </p>
          {!booking.identity_verified ? (
            <p className="mt-0.5 text-[11px] text-amber-700">{t('hospitality.idRequired')}</p>
          ) : null}
          {booking.damage_found ? (
            <p className="mt-0.5 text-[11px] text-danger-700">{booking.audit_notes}</p>
          ) : null}
        </div>
        <div className="flex flex-wrap gap-1">{children}</div>
      </div>
    </article>
  );
}

function InquiryRow({ inquiry, t, onTriage }: { inquiry: HospitalityInquiry; t: (key: string) => string; onTriage: (stage: string) => void }) {
  const next: Record<string, string | null> = {
    new: 'in_progress',
    in_progress: 'wants_to_book',
    wants_to_book: 'resolved_closed',
    resolved_closed: null,
  };
  const nextStage = next[inquiry.stage];
  return (
    <article className="rounded border border-neutral-100 bg-neutral-50 p-2">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-xs font-semibold text-neutral-900">{inquiry.subject}</p>
          <p className="text-[11px] text-neutral-600">
            {inquiry.contact_name} · {inquiry.channel} · {t(`hospitality.inquiryStage.${inquiry.stage}`)}
          </p>
          {inquiry.closed_reason ? <p className="text-[11px] text-neutral-500">{inquiry.closed_reason}</p> : null}
        </div>
        {nextStage ? (
          <button type="button" onClick={() => onTriage(nextStage)} className="rounded border border-neutral-300 bg-white px-2 py-1 text-[11px] text-neutral-700 hover:bg-neutral-100">
            {t(`hospitality.inquiryStage.${nextStage}`)}
          </button>
        ) : null}
      </div>
    </article>
  );
}

function AssetRow({ asset, t, onReserve, onRelease }: { asset: HospitalityAsset; t: (key: string) => string; onReserve: () => void; onRelease: () => void }) {
  return (
    <article className="rounded border border-neutral-100 bg-neutral-50 p-2">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-xs font-semibold text-neutral-900">{asset.name}</p>
          <p className="text-[11px] text-neutral-600">
            {t(`hospitality.assetCategory.${asset.category}`)} · {t(`hospitality.assetStatus.${asset.status}`)} · {asset.rate} XAF
          </p>
          <p className="text-[11px] text-neutral-500">
            {asset.location || '—'} · {asset.capacity} {t('hospitality.people')}
          </p>
        </div>
        <div className="flex gap-1">
          {asset.status === 'available' ? <ActionButton label={t('hospitality.reserve')} onClick={onReserve} /> : null}
          {asset.status === 'reserved' ? <ActionButton label={t('hospitality.release')} onClick={onRelease} /> : null}
        </div>
      </div>
    </article>
  );
}

function ContactRow({ contact, t, onVerify }: { contact: HospitalityContact; t: (key: string) => string; onVerify: () => void }) {
  return (
    <article className="rounded border border-neutral-100 bg-neutral-50 p-2">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-xs font-semibold text-neutral-900">{contact.full_name}</p>
          <p className="text-[11px] text-neutral-600">
            {contact.email || '—'} · {contact.phone || '—'} · {t(`hospitality.segment.${contact.guest_segment}`)}
          </p>
          <p className={`text-[11px] ${contact.identity_verified ? 'text-emerald-700' : 'text-amber-700'}`}>
            {contact.identity_verified ? t('hospitality.identityVerified') : t('hospitality.identityMissing')}
          </p>
        </div>
        {!contact.identity_verified ? <ActionButton label={t('hospitality.verify')} onClick={onVerify} /> : null}
      </div>
    </article>
  );
}

function TaskRow({ task, t, onComplete }: { task: HousekeepingTask; t: (key: string) => string; onComplete: () => void }) {
  return (
    <article className="rounded border border-neutral-100 bg-neutral-50 p-2">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-xs font-semibold text-neutral-900">{task.asset_name}</p>
          <p className="text-[11px] text-neutral-600">{t(`hospitality.taskType.${task.task_type}`)} · {task.status}</p>
          {task.notes ? <p className="text-[11px] text-neutral-500">{task.notes}</p> : null}
        </div>
        {task.status !== 'done' ? <ActionButton label={t('hospitality.markDone')} onClick={onComplete} /> : null}
      </div>
    </article>
  );
}

interface FormField {
  key: string;
  label: string;
  type?: string;
  required?: boolean;
  options?: string[];
  labels?: string[];
  multiline?: boolean;
}

function SimpleForm({
  title,
  fields,
  pending,
  onCancel,
  onSubmit,
}: {
  title: string;
  fields: FormField[];
  pending: boolean;
  onCancel: () => void;
  onSubmit: (values: Record<string, string>) => void;
}) {
  const { t } = useTranslation();
  const [values, setValues] = useState<Record<string, string>>({});
  const set = (key: string, value: string) => setValues((v) => ({ ...v, [key]: value }));
  const valid = fields.every((field) => !field.required || (values[field.key] ?? '').trim());
  return (
    <form
      className="space-y-3 rounded border border-neutral-200 bg-neutral-50 p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (valid) onSubmit(values);
      }}
    >
      <h2 className="text-sm font-semibold text-neutral-800">{title}</h2>
      <div className="grid gap-2 sm:grid-cols-2">
        {fields.map((field) => (
          <label key={field.key} className="block text-xs text-neutral-600">
            {field.label}
            {field.options ? (
              <select
                value={values[field.key] ?? ''}
                onChange={(e) => set(field.key, e.target.value)}
                required={field.required}
                className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
              >
                <option value="">—</option>
                {field.options.map((option, index) => (
                  <option key={option} value={option}>
                    {field.labels?.[index] ?? t(`hospitality.option.${option}`, { defaultValue: option.replace('_', ' ') })}
                  </option>
                ))}
              </select>
            ) : field.multiline ? (
              <textarea
                value={values[field.key] ?? ''}
                onChange={(e) => set(field.key, e.target.value)}
                required={field.required}
                rows={2}
                className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
              />
            ) : (
              <input
                type={field.type ?? 'text'}
                value={values[field.key] ?? ''}
                onChange={(e) => set(field.key, e.target.value)}
                required={field.required}
                className="mt-1 w-full rounded border border-neutral-300 px-2 py-1 text-sm"
              />
            )}
          </label>
        ))}
      </div>
      <div className="flex gap-2">
        <button type="submit" disabled={pending || !valid} className="rounded bg-primary-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-primary-800 disabled:opacity-50">
          {pending ? t('common.saving') : t('common.save')}
        </button>
        <button type="button" onClick={onCancel} className="rounded border border-neutral-300 bg-white px-3 py-1.5 text-xs text-neutral-700 hover:bg-neutral-100">
          {t('common.cancel')}
        </button>
      </div>
    </form>
  );
}
