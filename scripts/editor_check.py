"""Import the actual workflow with Chromium and detect placeholder node types."""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

graph=json.loads(Path('/opt/ComfyUI/user/default/workflows/Krea2-Lite.json').read_text())
with sync_playwright() as p:
    browser=p.chromium.launch(args=['--no-sandbox','--disable-dev-shm-usage'])
    page=browser.new_page()
    page.goto('http://127.0.0.1:8188/')
    # GraphCanvas publishes these globals after awaiting app.setup(), including
    # extension and node registration. The DOM canvas appears earlier.
    page.on("pageerror", lambda error: print(f"Editor page error: {error}", flush=True))
    page.wait_for_function("""() => {
      const app = window.app;
      return !!window.graph && app?.rootGraph === window.graph
        && typeof app.canvas?.setGraph === 'function'
        && !!window.LiteGraph?.registered_node_types?.SaveImage;
    }""", timeout=120000)
    result=page.evaluate("""async g=>{
      const app=window.app;
      await app.loadGraphData(g);
      const missing=[];
      for(const graph of [g,...g.definitions.subgraphs]){
        for(const n of graph.nodes){
          if(!g.definitions.subgraphs.some(s=>s.id===n.type) && !window.LiteGraph.registered_node_types[n.type]) missing.push(n.type);
        }
      }
      return {missing,count:app.graph._nodes.length};
    }""",graph)
    assert result['count']==len(graph['nodes']) and not result['missing'],result
    browser.close()

