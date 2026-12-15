// Injected as the body of a CLI invocation. No access to a user's active tab.
/** @param {string} uuid */
async function openReady(uuid) {
  const control = eda.dmt_EditorControl;
  const tab = await control.openDocument(uuid);
  if (!tab || !await control.waitForDocumentReady(tab, 45000)) {
    throw new Error('Document did not load: ' + uuid);
  }
  return tab;
}

/** @param {Blob | undefined} image */
async function png(image) {
  if (!image || !image.size) throw new Error('Empty image export');
  const bytes = new Uint8Array(await image.arrayBuffer());
  let data = '';
  for (let i = 0; i < bytes.length; i += 16384) {
    data += String.fromCharCode(...bytes.subarray(i, i + 16384));
  }
  return btoa(data);
}

/** @param {SCH_ManufactureData | PCB_ManufactureData} api */
async function netlist(api) {
  const file = await api.getNetlistFile('netlist', /** @type {ESYS_NetlistType} */ ('JLCEDA'));
  if (!file) throw new Error('Client did not export netlist');
  return JSON.parse(await file.text());
}

/** @param {{net:string, width:number, height:number, inset:number}} plane */
async function fillBottom({net, width, height, inset}) {
  const rect = eda.pcb_MathPolygon.createPolygon(
    ['R', inset, height - inset, width - 2 * inset, height - 2 * inset, 0, 0]);
  if (!rect) throw new Error('Invalid pour boundary');
  const border = await eda.pcb_PrimitivePour.create(
    net, 2, rect, /** @type {EPCB_PrimitivePourFillMethod} */ ('solid'), false, 'Bottom plane', 5, 10, false);
  if (!border) throw new Error('Pour not created');
  const filled = await border.rebuildCopperRegion();
  if (!filled || !filled.getState_PourFills().length) throw new Error('Empty pour');
  return {id: border.getState_PrimitiveId(), regions: filled.getState_PourFills().length};
}

async function designators() {
  return (await eda.pcb_PrimitiveAttribute.getAll()).filter(
    a => a.getState_Key() === 'Designator' && a.getState_Layer() === 3);
}

/** @param {string[] | undefined} fixed  Undefined selects routing at the supplied placements. */
async function automatic(fixed) {
  const parts = await eda.pcb_PrimitiveComponent.getAll();
  for (const ref of fixed ?? []) {
    const c = parts.find(p => p.getState_Designator() === ref);
    if (!c || !await eda.pcb_PrimitiveComponent.modify(c.getState_PrimitiveId(), {primitiveLock:true})) {
      throw new Error('Unable to lock ' + ref);
    }
  }
  const pcb = eda.pcb_Document;
  const job = fixed ? await pcb.startAutoLayout() : await pcb.startAutoRouting();
  const deadline = Date.now() + 180000;
  while (Date.now() < deadline) {
    await new Promise(resolve => setTimeout(resolve, 800));
    const status = await pcb.getAutoJobStatus(job.jobId);
    if (!status || status.error || ['failed','canceled'].includes(status.state)) {
      throw new Error('PCB job failed: ' + JSON.stringify(status));
    }
    if (status.state === 'completed') {
      if (status.partial || !await pcb.save()) throw new Error('Partial PCB job or save failed');
      return status;
    }
  }
  await pcb.cancelAutoJob(job.jobId);
  throw new Error('PCB job timed out');
}

// Read live primitives after reopening. The disk log may also contain deleted LINEs.
async function routing() {
  const lines = await eda.pcb_PrimitiveLine.getAll();
  const vias = await eda.pcb_PrimitiveVia.getAll();
  const arcs = await eda.pcb_PrimitiveArc.getAll();
  return {
    copperLayers:await eda.pcb_Layer.getTheNumberOfCopperLayers(),
    tracks: lines.filter(t => [1,2].includes(t.getState_Layer())).map(t => ({
      net:t.getState_Net(), layer:t.getState_Layer(), width:t.getState_LineWidth(),
      points:[[t.getState_StartX(), t.getState_StartY()], [t.getState_EndX(), t.getState_EndY()]]
    })),
    vias: vias.map(v => ({
      net:v.getState_Net(), at:[v.getState_X(), v.getState_Y()],
      diameter:v.getState_Diameter(), drill:v.getState_HoleDiameter()
    })),
    arcs:arcs.filter(a => [1,2].includes(a.getState_Layer())).length,
    // Inner copper is outside the two-layer recipe. Ignore silk, outlines and other graphics.
    inner:[...lines, ...arcs].filter(t => t.getState_Layer() >= 15 && t.getState_Layer() <= 44).length,
    specialVias:vias.filter(v => v.getState_ViaType() !== 0).length
  };
}

/** @param {{pcb:boolean, plane?:Parameters<typeof fillBottom>[0], silk?:Record<string,number[]>, images?:boolean, fixed?:string[], route?:boolean, capture?:boolean}} options */
async function inspectProject(options) {
  // open may return before the new render has a current project.
  const deadline = Date.now() + 45000;
  while (!await eda.dmt_Project.waitForReady(undefined, 3000)) {
    if (Date.now() >= deadline) throw new Error('Project did not load');
    await new Promise(resolve => setTimeout(resolve, 400));
  }
  const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
  const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
  if (!pages.length || new Set(pages.map(p => p.parentSchematicUuid)).size !== 1 ||
      (options.pcb && pcbs.length !== 1)) throw new Error('Expected one schematic and, if requested, one PCB');
  if (options.fixed || options.route) {
    await openReady(pcbs[0].uuid);
    return automatic(options.fixed);
  }
  if (options.plane || options.silk) {
    await openReady(pcbs[0].uuid);
    for (const a of await designators()) {
      const pos = options.silk?.[a.getState_Value()];
      if (!pos) continue;
      const [x,y,rotation=0] = pos;
      if (!await eda.pcb_PrimitiveAttribute.modify(a.getState_PrimitiveId(),
        {x, y, rotation, fontSize:36, lineWidth:6, valueVisible:true})) throw new Error('Silk update failed');
    }
    const plane = options.plane ? await fillBottom(options.plane) : undefined;
    if (!await eda.pcb_Document.save()) throw new Error('Save failed');
    return {plane, saved:true};
  }
  const images = [];
  for (const page of pages) {
    await openReady(page.uuid);
    if (options.images) images.push(await png(await eda.sch_ManufactureData.getPngFile(page.name, {width:2400})));
  }
  const sch = {
    raw: await netlist(eda.sch_ManufactureData),
    passed: await eda.sch_Drc.check(true, false, false),
    errors: await eda.sch_Drc.check(true, false, true)
  };
  if (!options.pcb) return {sch, images};
  const tab = await openReady(pcbs[0].uuid);
  // Local DRC uses a scalar clearance. Preserve the client's actual per-object
  // matrix and net bindings so a disagreement can be reviewed without guessing.
  const config = await eda.pcb_Drc.getCurrentRuleConfiguration();
  // The grouped errors and the status must refer to the same strict run.
  const errors = await eda.pcb_Drc.check(true, false, true);
  const drc = await eda.pcb_Drc.getDrcResult();
  const pcb = {
    routing: options.capture ? await routing() : undefined,
    physics: options.capture ? {
      track:config?.config?.Physics?.Track, via:config?.config?.Physics?.['Via Size']
    } : undefined,
    spacing: {
      preset: await eda.pcb_Drc.getCurrentRuleConfigurationName(),
      rules: config?.config?.Spacing?.['Safe Spacing'],
      nets: await eda.pcb_Drc.getNetRules()
    },
    raw: await netlist(eda.pcb_ManufactureData),
    passed: drc.state === 'passed' && errors.length === 0,
    errors, drc,
    ratlines: await eda.pcb_Document.getRatlines({limit:200})
  };
  const placements = (await eda.pcb_PrimitiveComponent.getAll()).map(c => ({
    ref:c.getState_Designator(), x:c.getState_X(), y:c.getState_Y(), angle:c.getState_Rotation(),
    layer:c.getState_Layer(), locked:c.getState_PrimitiveLock()
  }));
  const fills = await eda.pcb_PrimitivePoured.getAll();
  const pours = (await eda.pcb_PrimitivePour.getAll()).map(p => ({
    net:p.getState_Net(), layer:p.getState_Layer(), id:p.getState_PrimitiveId(),
    regions:fills.filter(f => f.getState_PourPrimitiveId() === p.getState_PrimitiveId())
      .reduce((sum, f) => sum + f.getState_PourFills().length, 0)
  }));
  if (options.images) {
    if (!await eda.pcb_Document.zoomToBoardOutline()) throw new Error('Cannot fit board outline');
    // The renderer paints asynchronously after the viewport changes.
    await new Promise(resolve => setTimeout(resolve, 700));
    images.push(await png(await eda.dmt_EditorControl.getCurrentRenderedAreaImage(tab)));
  }
  const silk = (await designators()).map(a => ({
    ref:a.getState_Value(), x:a.getState_X(), y:a.getState_Y(), angle:a.getState_Rotation(),
    visible:a.getState_ValueVisible()
  }));
  return {sch, pcb, placements, pours, silk, images};
}
