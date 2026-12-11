"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

export interface EligibleExec {
  employee_id: string;
  username: string;
  name: string;
  phone: string;
  branch_id: string;
  branch_name: string;
}

export interface EligibleVehicle {
  vehicle_id: string;
  title: string;
  make: string;
  model: string;
  variant: string;
  year: number;
  fuel: string;
  transmission: string | null;
  price: number;
  price_text: string;
  status: string;
  branch: string;
  eligible_executives: EligibleExec[];
  branch_manager: { name: string; phone: string; branch_name: string } | null;
}

interface AssignHotLeadModalProps {
  open: boolean;
  onClose: () => void;
  onAssigned: (opportunity: { lead_id: string; vehicle_title: string; branch_name: string }) => void;
  phone: string;
  customerName: string;
  sourceNumberId: string;
  conversationKey?: string;
  qualificationSource?: string;
  forwardingMmName?: string;
  defaultRequirements?: string;
  defaultSummary?: string;
}

export default function AssignHotLeadModal({
  open,
  onClose,
  onAssigned,
  phone,
  customerName,
  sourceNumberId,
  conversationKey = "",
  qualificationSource = "AI",
  forwardingMmName = "",
  defaultRequirements = "",
  defaultSummary = "",
}: AssignHotLeadModalProps) {
  const [vehicleSearch, setVehicleSearch] = useState("");
  const [vehicles, setVehicles] = useState<EligibleVehicle[]>([]);
  const [loadingVehicles, setLoadingVehicles] = useState(false);
  const [selectedVehicleId, setSelectedVehicleId] = useState("");
  const [targetExec, setTargetExec] = useState("");
  const [requirementsText, setRequirementsText] = useState(defaultRequirements);
  const [summaryText, setSummaryText] = useState(defaultSummary);
  const [notes, setNotes] = useState("");
  const [duplicateMsg, setDuplicateMsg] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [confirmStep, setConfirmStep] = useState(false);

  useEffect(() => {
    if (!open) return;
    setRequirementsText(defaultRequirements);
    setSummaryText(defaultSummary);
    setNotes("");
    setError("");
    setDuplicateMsg("");
    setSelectedVehicleId("");
    setTargetExec("");
    setConfirmStep(false);
    loadVehicles("");
  }, [open, phone, sourceNumberId, defaultRequirements, defaultSummary]);

  async function loadVehicles(q: string) {
    setLoadingVehicles(true);
    try {
      const data = await apiFetch<{ vehicles: EligibleVehicle[] }>(
        `/inventory/eligible?q=${encodeURIComponent(q)}`
      );
      setVehicles(data.vehicles || []);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to load eligible vehicles.");
    } finally {
      setLoadingVehicles(false);
    }
  }

  const selectedVehicle = vehicles.find((v) => v.vehicle_id === selectedVehicleId) || null;
  const selectedExecObj =
    selectedVehicle?.eligible_executives.find((e) => e.username === targetExec) || null;

  useEffect(() => {
    if (!open || !selectedVehicleId || !phone) {
      setDuplicateMsg("");
      return;
    }
    apiFetch<{ duplicate: boolean; message?: string }>(
      `/opportunities/check-duplicate?phone=${encodeURIComponent(phone)}&vehicle_id=${encodeURIComponent(selectedVehicleId)}`
    )
      .then((d) => setDuplicateMsg(d.duplicate ? d.message || "Duplicate active opportunity exists." : ""))
      .catch(() => {});
  }, [open, selectedVehicleId, phone]);

  if (!open) return null;

  async function handleSubmit() {
    if (!selectedVehicle || !targetExec) {
      setError("Please select an available vehicle and an eligible Sales Executive.");
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      const idem = `hl_${phone}_${selectedVehicle.vehicle_id}_${Date.now()}`;
      const res = await apiFetch<{ opportunity: { lead_id: string; vehicle_title: string; branch_id: string } }>(
        "/opportunities/assign-hot",
        {
          method: "POST",
          body: JSON.stringify({
            conversation_key: conversationKey,
            phone,
            customer_name: customerName,
            source_number_id: sourceNumberId,
            vehicle_id: selectedVehicle.vehicle_id,
            expected_branch: selectedVehicle.branch,
            target_exec_username: targetExec,
            requirements_text: requirementsText,
            conversation_summary: summaryText,
            notes,
            idempotency_key: idem,
          }),
        }
      );
      onAssigned({
        lead_id: res.opportunity.lead_id,
        vehicle_title: selectedVehicle.title,
        branch_name: selectedVehicle.branch,
      });
      onClose();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Assignment failed.");
      setConfirmStep(false);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" role="dialog" aria-modal="true">
      <div className="bg-white rounded-2xl border border-slate-200 max-w-xl w-full max-h-[90vh] overflow-y-auto p-5 space-y-4">
        <div className="flex items-center justify-between border-b border-slate-100 pb-3">
          <div>
            <h2 className="text-base font-bold text-slate-900">Assign Hot Lead</h2>
            <p className="text-xs text-slate-500">
              {customerName || phone} · {phone}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-sm px-2.5 py-1 rounded-lg border border-slate-200 hover:bg-slate-50"
          >
            Close
          </button>
        </div>

        {error ? (
          <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-lg text-xs flex items-center justify-between gap-2">
            <span>{error}</span>
            <button
              type="button"
              onClick={() => loadVehicles(vehicleSearch)}
              className="px-2 py-1 bg-white border border-red-300 rounded text-red-700 font-medium"
            >
              Refresh Inventory
            </button>
          </div>
        ) : null}

        {duplicateMsg ? (
          <div className="p-3 bg-amber-50 border border-amber-300 text-amber-800 rounded-lg text-xs">
            {duplicateMsg}
          </div>
        ) : null}

        {!confirmStep ? (
          <div className="space-y-3">
            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">
                1. Search &amp; Select Available Vehicle
              </label>
              <div className="flex gap-2 mb-2">
                <input
                  type="text"
                  value={vehicleSearch}
                  onChange={(e) => setVehicleSearch(e.target.value)}
                  placeholder="Search make, model, branch, or ID…"
                  className="flex-1 px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
                />
                <button
                  type="button"
                  onClick={() => loadVehicles(vehicleSearch)}
                  className="px-3 py-1.5 bg-slate-100 hover:bg-slate-200 rounded-lg text-xs font-medium"
                >
                  Search
                </button>
              </div>
              <select
                aria-label="Available vehicle"
                value={selectedVehicleId}
                onChange={(e) => {
                  setSelectedVehicleId(e.target.value);
                  setTargetExec("");
                }}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm bg-white"
              >
                <option value="">
                  {loadingVehicles ? "Loading available vehicles…" : "— Select an available vehicle —"}
                </option>
                {vehicles.map((v) => (
                  <option key={v.vehicle_id} value={v.vehicle_id}>
                    {v.title} ({v.vehicle_id}) · {v.price_text} · {v.branch}
                  </option>
                ))}
              </select>
            </div>

            {selectedVehicle ? (
              <div className="p-3 bg-slate-50 border border-slate-200 rounded-xl text-xs space-y-1">
                <div>
                  <span className="font-semibold">Physical Branch (auto-resolved):</span>{" "}
                  <span className="font-bold text-slate-900">{selectedVehicle.branch}</span>
                </div>
                <div>
                  <span className="font-semibold">Vehicle Specs:</span>{" "}
                  {selectedVehicle.year} · {selectedVehicle.fuel} · {selectedVehicle.transmission || "N/A"} ·{" "}
                  {selectedVehicle.price_text}
                </div>
                <div>
                  <span className="font-semibold">Branch Manager:</span>{" "}
                  {selectedVehicle.branch_manager
                    ? `${selectedVehicle.branch_manager.name} (${selectedVehicle.branch_manager.phone || "No phone"})`
                    : "Not assigned"}
                </div>
              </div>
            ) : null}

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">
                2. Select Eligible Sales Executive ({selectedVehicle ? selectedVehicle.branch : "Pick vehicle first"})
              </label>
              <select
                aria-label="Eligible sales executive"
                value={targetExec}
                onChange={(e) => setTargetExec(e.target.value)}
                disabled={!selectedVehicle}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm bg-white disabled:bg-slate-100"
              >
                <option value="">— Select Sales Executive —</option>
                {(selectedVehicle?.eligible_executives || []).map((ex) => (
                  <option key={ex.username} value={ex.username}>
                    {ex.name} ({ex.phone || ex.username}) · {ex.branch_name}
                  </option>
                ))}
              </select>
              {selectedVehicle && selectedVehicle.eligible_executives.length === 0 ? (
                <p className="text-xs text-red-600 mt-1">
                  No active Sales Executives are assigned to {selectedVehicle.branch}.
                </p>
              ) : null}
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">Customer Requirements</label>
              <input
                type="text"
                value={requirementsText}
                onChange={(e) => setRequirementsText(e.target.value)}
                className="w-full px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
                placeholder="Model, budget, fuel preference…"
              />
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">Conversation Summary</label>
              <textarea
                value={summaryText}
                onChange={(e) => setSummaryText(e.target.value)}
                rows={2}
                className="w-full px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
                placeholder="Key buyer context from WhatsApp chat…"
              />
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">Assignment Notes</label>
              <input
                type="text"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                className="w-full px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
                placeholder="Urgent callback / visit time…"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2 border-t border-slate-100">
              <button
                type="button"
                onClick={onClose}
                className="px-3 py-2 rounded-lg border border-slate-300 text-xs font-medium"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={!selectedVehicle || !targetExec || Boolean(duplicateMsg)}
                onClick={() => setConfirmStep(true)}
                className="px-4 py-2 rounded-lg bg-zinc-900 text-white text-xs font-semibold disabled:opacity-50"
              >
                Review Assignment
              </button>
            </div>
          </div>
        ) : (
          <div className="space-y-3">
            <div className="p-3.5 bg-slate-50 border border-slate-200 rounded-xl text-xs space-y-1.5">
              <div className="font-bold text-slate-900 text-sm mb-1">Confirm Hot Lead Assignment</div>
              <div><span className="font-semibold">Customer:</span> {customerName || phone} ({phone})</div>
              <div><span className="font-semibold">Vehicle:</span> {selectedVehicle?.title} ({selectedVehicle?.vehicle_id})</div>
              <div><span className="font-semibold">Physical Branch:</span> {selectedVehicle?.branch}</div>
              <div>
                <span className="font-semibold">Sales Executive:</span>{" "}
                {selectedExecObj ? `${selectedExecObj.name} (${selectedExecObj.phone || selectedExecObj.username})` : targetExec}
              </div>
              <div>
                <span className="font-semibold">Branch Manager:</span>{" "}
                {selectedVehicle?.branch_manager
                  ? `${selectedVehicle.branch_manager.name} (${selectedVehicle.branch_manager.phone || "—"})`
                  : "—"}
              </div>
              <div><span className="font-semibold">Qualification Source:</span> {qualificationSource}</div>
              {forwardingMmName ? <div><span className="font-semibold">Forwarding Manager:</span> {forwardingMmName}</div> : null}
              {summaryText ? <div><span className="font-semibold">Summary:</span> {summaryText}</div> : null}
            </div>

            <div className="flex justify-end gap-2 pt-2 border-t border-slate-100">
              <button
                type="button"
                onClick={() => setConfirmStep(false)}
                className="px-3 py-2 rounded-lg border border-slate-300 text-xs font-medium"
              >
                Back
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={handleSubmit}
                className="px-4 py-2 rounded-lg bg-emerald-700 hover:bg-emerald-800 text-white text-xs font-semibold disabled:opacity-50"
              >
                {submitting ? "Assigning…" : "Confirm & Assign Lead"}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
