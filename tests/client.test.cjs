// Load the same script body that LCFlow sends to the desktop, with a fake editor.
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {test} = require('node:test');
const source = readFileSync(join(__dirname, '../lcflow/client.js'), 'utf8');
const load = new Function('eda', 'setTimeout', source + '\nreturn {routing, automatic};');

test('only outer copper lines are editable, unsupported primitives remain visible', async () => {
  const layer = id => ({getState_Layer: () => id});
  const line = id => ({
    ...layer(id), getState_Net: () => 'VCC', getState_LineWidth: () => 10,
    getState_StartX: () => 1, getState_StartY: () => 2, getState_EndX: () => 3, getState_EndY: () => 4
  });
  const {routing} = load({
    pcb_Layer: {getTheNumberOfCopperLayers: async () => 4},
    pcb_PrimitiveLine: {getAll: async () => [line(1), line(2), layer(3), layer(11), layer(15)]},
    pcb_PrimitiveArc: {getAll: async () => [layer(2), layer(3), layer(44)]},
    pcb_PrimitiveVia: {getAll: async () => []}
  });
  const data = await routing();
  assert.equal(data.copperLayers, 4);
  assert.deepEqual(data.tracks.map(t => t.layer), [1, 2]);
  assert.equal(data.inner, 2);
  assert.equal(data.arcs, 1);
});

test('incomplete routing cannot trigger save', async () => {
  let saved = false;
  const {automatic} = load({
    pcb_PrimitiveComponent: {getAll: async () => []},
    pcb_Document: {
      startAutoRouting: async () => ({jobId: 'job'}),
      getAutoJobStatus: async () => ({state: 'completed', partial: true}),
      save: async () => { saved = true; return true; }
    }
  }, resolve => resolve());
  await assert.rejects(automatic(), /Partial/);
  assert.equal(saved, false);
});
