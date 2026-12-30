import { DetectionItem, DetectionType, ReportRow } from "../types";

export const ANGLE_CHECKING_OPTIONS = ["Angle Protractor", "CMM", "Profile Projector"];

/**
 * Extract the largest numeric mm deviation from a tolerance string,
 * mirroring backend `engineering_notes_detector._extract_tolerance_value_mm`.
 */
export function extractToleranceValueMm(tolerance: string): number | null {
  const s = (tolerance || "").trim();
  if (!s || s.includes("°") || s.includes("'") || /\bdeg\b/i.test(s)) {
    return null;
  }
  let cleaned = s.replace(/\(?\b(?:DIN\s*)?ISO\s*2768[^)]*\)?/gi, "");
  cleaned = cleaned.replace(/\b[A-Za-z]{1,2}\d{1,2}\b/g, "");
  cleaned = cleaned.replace(/(\d)\s*mm\b/gi, "$1");

  let maxVal = 0;
  const re = /(?:^|[^A-Za-z])(\d+(?:[.,]\d+)?)(?![A-Za-z])/g;
  for (const m of cleaned.matchAll(re)) {
    const v = Math.abs(Number(m[1].replace(",", ".")));
    if (Number.isFinite(v) && v > maxVal) {
      maxVal = v;
    }
  }
  return maxVal > 0 ? maxVal : null;
}

/**
 * Compute updated Checking Method when a row or detection tolerance changes.
 * Returns `null` when the characteristic uses a fixed non-dimensional method
 * (Material, Surface Code, Surface Treatment, Roughness, Special Note, GD&T).
 */
export function computeCheckingMethodForTolerance(opts: {
  parameter?: string;
  subtype?: string;
  type?: DetectionType;
  specification?: string;
  tolerance: string;
  unit?: string;
  currentCheckingMethod?: string;
}): string | null {
  const param = (opts.parameter || "").toLowerCase();
  const sub = (opts.subtype || "").toLowerCase();
  const unit = (opts.unit || "").toLowerCase();
  const spec = opts.specification || "";
  const tol = opts.tolerance || "";

  if (
    opts.type === "Roughness" ||
    opts.type === "Material" ||
    opts.type === "SurfaceCode" ||
    opts.type === "Surface" ||
    opts.type === "Note" ||
    opts.type === "GD&T" ||
    param.includes("roughness") ||
    param.includes("material") ||
    param.includes("surface code") ||
    param.includes("surface treatment") ||
    param.includes("special") ||
    param.includes("gd&t") ||
    sub === "roughness" ||
    sub === "surface_finish" ||
    sub === "material" ||
    sub === "surface_code" ||
    sub === "natural_surface_code" ||
    sub === "surface_treatment" ||
    sub === "natural_surface" ||
    sub === "note" ||
    sub === "gdt"
  ) {
    return null;
  }

  if (
    unit === "degree" ||
    unit === "deg" ||
    param.includes("angular") ||
    spec.includes("°") ||
    tol.includes("°") ||
    sub === "angular" ||
    sub === "compound"
  ) {
    if (opts.currentCheckingMethod && ANGLE_CHECKING_OPTIONS.includes(opts.currentCheckingMethod)) {
      return opts.currentCheckingMethod;
    }
    return "Angle Protractor";
  }

  if (param.includes("radius") || sub === "radius") {
    return "Radius Gauge";
  }
  if (param.includes("thread") || sub === "thread") {
    return "Thread Plug / Ring Gauge";
  }

  const tolVal = extractToleranceValueMm(tol);
  if (tolVal !== null) {
    if (tolVal <= 0.1) return "Micrometer";
    if (tolVal < 1.0) return "Vernier / Height Gauge";
    return "Measuring Tape";
  }

  if (param.includes("diameter") || sub === "diameter") {
    return "Pin Gauge / Vernier Caliper";
  }
  if (param.includes("slot") || sub === "slot") {
    return "Vernier Caliper / Pin Gauge";
  }
  if (param.includes("depth") || sub === "depth") {
    return "Depth Micrometer / Vernier Gauge";
  }
  if (param.includes("chamfer") || sub === "chamfer") {
    return "Bevel Protractor / Vernier Caliper";
  }
  return "Vernier Caliper / Micrometer";
}

export function checkingMethodFromReportRow(row: ReportRow, newTolerance: string): string | null {
  return computeCheckingMethodForTolerance({
    parameter: row.parameter,
    specification: row.specification,
    tolerance: newTolerance,
    unit: row.unit,
    currentCheckingMethod: row.checking_method,
  });
}

export function checkingMethodFromDetection(det: DetectionItem, newTolerance: string): string | null {
  return computeCheckingMethodForTolerance({
    parameter: det.parameter,
    subtype: det.subtype,
    type: det.type,
    specification: det.specification || det.nominal,
    tolerance: newTolerance,
    unit: det.unit,
    currentCheckingMethod: det.checking_method,
  });
}
