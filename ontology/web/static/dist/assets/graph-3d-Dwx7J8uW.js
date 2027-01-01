import{J as e,K as t,X as n,c as r,l as i,q as a}from"./verified-seal-D_WkT_ye.js";import{F as o,S as s,_ as c,a as l,c as u,d,f,g as p,h as m,i as h,l as g,m as _,n as ee,o as v,p as y,r as b,s as x,t as S,u as C,v as w,x as T}from"./types-BcHiYoHX.js";import{A as te,B as E,C as D,D as O,E as k,F as A,H as j,I as ne,L as re,M,N as ie,O as N,P as ae,R as oe,S as se,T as ce,U as le,V as ue,_ as de,a as fe,b as pe,c as me,d as he,f as ge,g as _e,h as ve,i as ye,j as be,k as xe,l as Se,m as P,n as Ce,o as we,p as Te,r as Ee,s as De,t as Oe,u as ke,v as Ae,w as je,x as Me,y as Ne,z as Pe}from"./three-DEf00XFY.js";import{a as Fe,c as Ie,i as Le,l as Re,o as ze,s as Be}from"./graph-Cv5Z2cQu.js";var F=n(a(),1);function Ve(e){Ue(e);let t=He(e);return e.on=t.on,e.off=t.off,e.fire=t.fire,e}function He(e){let t=Object.create(null);return{on:function(n,r,i){if(typeof r!=`function`)throw Error(`callback is expected to be a function`);let a=t[n];return a||=t[n]=[],a.push({callback:r,ctx:i}),e},off:function(n,r){if(n===void 0)return t=Object.create(null),e;if(t[n]){if(typeof r!=`function`)delete t[n];else{let e=t[n];for(let t=0;t<e.length;++t)e[t].callback===r&&e.splice(t,1)}}return e},fire:function(n){let r=t[n];if(!r)return e;let i;arguments.length>1&&(i=Array.prototype.slice.call(arguments,1));for(let e=0;e<r.length;++e){let t=r[e];t.callback.apply(t.ctx,i)}return e}}}function Ue(e){if(!e)throw Error(`Eventify cannot use falsy object as events subject`);let t=[`on`,`fire`,`off`];for(let n=0;n<t.length;++n)if(e.hasOwnProperty(t[n]))throw Error(`Subject cannot be eventified, since it already has property '`+t[n]+`'`)}var We=Ge;function Ge(e){if(e||={},`uniqueLinkId`in e&&(console.warn("ngraph.graph: Starting from version 0.14 `uniqueLinkId` is deprecated.\nUse `multigraph` option instead\n",`
`,`Note: there is also change in default behavior: From now on each graph
is considered to be not a multigraph by default (each edge is unique).`),e.multigraph=e.uniqueLinkId),e.multigraph===void 0&&(e.multigraph=!1),typeof Map!=`function`)throw Error("ngraph.graph requires `Map` to be defined. Please polyfill it before using ngraph");var t=new Map,n=new Map,r={},i=0,a=e.multigraph?y:v,o=[],s=j,c=j,l=j,u=j,d={version:20,addNode:h,addLink:ee,removeLink:C,removeNode:_,getNode:g,getNodeCount:b,getLinkCount:x,getEdgeCount:x,getLinksCount:x,getNodesCount:b,getLinks:S,forEachNode:M,forEachLinkedNode:O,forEachLink:D,beginUpdate:l,endUpdate:u,clear:E,hasLink:T,hasNode:g,getLink:T,getLinkById:te};return Ve(d),f(),d;function f(){var e=d.on;d.on=t;function t(){return d.beginUpdate=l=ne,d.endUpdate=u=re,s=p,c=m,d.on=e,e.apply(d,arguments)}}function p(e,t){o.push({link:e,changeType:t})}function m(e,t){o.push({node:e,changeType:t})}function h(e,n){if(e===void 0)throw Error(`Invalid node identifier`);l();var r=g(e);return r?(r.data=n,c(r,`update`)):(r=new Ke(e,n),c(r,`add`)),t.set(e,r),u(),r}function g(e){return t.get(e)}function _(e){var n=g(e);if(!n)return!1;l();var r=n.links;return r&&(r.forEach(w),n.links=null),t.delete(e),c(n,`remove`),u(),!0}function ee(e,t,r){l();var i=g(e)||h(e),o=g(t)||h(t),c=a(e,t,r),d=n.has(c.id);return n.set(c.id,c),qe(i,c),e!==t&&qe(o,c),s(c,d?`update`:`add`),u(),c}function v(e,t,r){var i=Ye(e,t),a=n.get(i);return a?(a.data=r,a):new Je(e,t,r,i)}function y(e,t,n){var i=Ye(e,t),a=r.hasOwnProperty(i);if(a||T(e,t)){a||(r[i]=0);var o=`@`+ ++r[i];i=Ye(e+o,t+o)}return new Je(e,t,n,i)}function b(){return t.size}function x(){return n.size}function S(e){var t=g(e);return t?t.links:null}function C(e,t){return t!==void 0&&(e=T(e,t)),w(e)}function w(e){if(!e||!n.get(e.id))return!1;l(),n.delete(e.id);var t=g(e.fromId),r=g(e.toId);return t&&t.links.delete(e),r&&r.links.delete(e),s(e,`remove`),u(),!0}function T(e,t){if(e!==void 0&&t!==void 0)return n.get(Ye(e,t))}function te(e){if(e!==void 0)return n.get(e)}function E(){l(),M(function(e){_(e.id)}),u()}function D(e){if(typeof e==`function`)for(var t=n.values(),r=t.next();!r.done;){if(e(r.value))return!0;r=t.next()}}function O(e,t,n){var r=g(e);if(r&&r.links&&typeof t==`function`)return n?A(r.links,e,t):k(r.links,e,t)}function k(e,n,r){for(var i,a=e.values(),o=a.next();!o.done;){var s=o.value,c=s.fromId===n?s.toId:s.fromId;if(i=r(t.get(c),s),i)return!0;o=a.next()}}function A(e,n,r){for(var i,a=e.values(),o=a.next();!o.done;){var s=o.value;if(s.fromId===n&&(i=r(t.get(s.toId),s),i))return!0;o=a.next()}}function j(){}function ne(){i+=1}function re(){--i,i===0&&o.length>0&&(d.fire(`changed`,o),o.length=0)}function M(e){if(typeof e!=`function`)throw Error(`Function is expected to iterate over graph nodes. You passed `+e);for(var n=t.values(),r=n.next();!r.done;){if(e(r.value))return!0;r=n.next()}}}function Ke(e,t){this.id=e,this.links=null,this.data=t}function qe(e,t){e.links?e.links.add(t):e.links=new Set([t])}function Je(e,t,n,r){this.fromId=e,this.toId=t,this.data=n,this.id=r}function Ye(e,t){return e.toString()+`👉 `+t.toString()}var Xe=e(((e,t)=>{t.exports=function(e){return e===0?`x`:e===1?`y`:e===2?`z`:`c`+(e+1)}})),I=e(((e,t)=>{var n=Xe();t.exports=function(e){return t;function t(t,r){let i=r&&r.indent||0,a=r&&r.join!==void 0?r.join:`
`,o=Array(i+1).join(` `),s=[];for(let r=0;r<e;++r){let e=n(r),i=r===0?``:o;s.push(i+t.replace(/{var}/g,e))}return s.join(a)}}})),Ze=e(((e,t)=>{var n=I();t.exports=r,t.exports.generateCreateBodyFunctionBody=i,t.exports.getVectorCode=o,t.exports.getBodyCode=a;function r(e,t){let n=i(e,t),{Body:r}=Function(n)();return r}function i(e,t){return`
${o(e,t)}
${a(e,t)}
return {Body: Body, Vector: Vector};
`}function a(e){let t=n(e),r=t(`{var}`,{join:`, `});return`
function Body(${r}) {
  this.isPinned = false;
  this.pos = new Vector(${r});
  this.force = new Vector();
  this.velocity = new Vector();
  this.mass = 1;

  this.springCount = 0;
  this.springLength = 0;
}

Body.prototype.reset = function() {
  this.force.reset();
  this.springCount = 0;
  this.springLength = 0;
}

Body.prototype.setPosition = function (${r}) {
  ${t(`this.pos.{var} = {var} || 0;`,{indent:2})}
};`}function o(e,t){let r=n(e),i=``;return t&&(i=`${r(`
   var v{var};
Object.defineProperty(this, '{var}', {
  set: function(v) { 
    if (!Number.isFinite(v)) throw new Error('Cannot set non-numbers to {var}');
    v{var} = v; 
  },
  get: function() { return v{var}; }
});`)}`),`function Vector(${r(`{var}`,{join:`, `})}) {
  ${i}
    if (typeof arguments[0] === 'object') {
      // could be another vector
      let v = arguments[0];
      ${r(`if (!Number.isFinite(v.{var})) throw new Error("Expected value is not a finite number at Vector constructor ({var})");`,{indent:4})}
      ${r(`this.{var} = v.{var};`,{indent:4})}
    } else {
      ${r(`this.{var} = typeof {var} === "number" ? {var} : 0;`,{indent:4})}
    }
  }
  
  Vector.prototype.reset = function () {
    ${r(`this.{var} = `,{join:``})}0;
  };`}})),Qe=e(((e,t)=>{var n=I(),r=Xe();t.exports=i,t.exports.generateQuadTreeFunctionBody=a,t.exports.getInsertStackCode=u,t.exports.getQuadNodeCode=l,t.exports.isSamePosition=o,t.exports.getChildBodyCode=c,t.exports.setChildBodyCode=s;function i(e){let t=a(e);return Function(t)()}function a(e){let t=n(e),i=2**e;return`
${u()}
${l(e)}
${o(e)}
${c(e)}
${s(e)}

function createQuadTree(options, random) {
  options = options || {};
  options.gravity = typeof options.gravity === 'number' ? options.gravity : -1;
  options.theta = typeof options.theta === 'number' ? options.theta : 0.8;

  var gravity = options.gravity;
  var updateQueue = [];
  var insertStack = new InsertStack();
  var theta = options.theta;

  var nodesCache = [];
  var currentInCache = 0;
  var root = newNode();

  return {
    insertBodies: insertBodies,

    /**
     * Gets root node if it is present
     */
    getRoot: function() {
      return root;
    },

    updateBodyForce: update,

    options: function(newOptions) {
      if (newOptions) {
        if (typeof newOptions.gravity === 'number') {
          gravity = newOptions.gravity;
        }
        if (typeof newOptions.theta === 'number') {
          theta = newOptions.theta;
        }

        return this;
      }

      return {
        gravity: gravity,
        theta: theta
      };
    }
  };

  function newNode() {
    // To avoid pressure on GC we reuse nodes.
    var node = nodesCache[currentInCache];
    if (node) {
${f(`      node.`)}
      node.body = null;
      node.mass = ${t(`node.mass_{var} = `,{join:``})}0;
      ${t(`node.min_{var} = node.max_{var} = `,{join:``})}0;
    } else {
      node = new QuadNode();
      nodesCache[currentInCache] = node;
    }

    ++currentInCache;
    return node;
  }

  function update(sourceBody) {
    var queue = updateQueue;
    var v;
    ${t(`var d{var};`,{indent:4})}
    var r; 
    ${t(`var f{var} = 0;`,{indent:4})}
    var queueLength = 1;
    var shiftIdx = 0;
    var pushIdx = 1;

    queue[0] = root;

    while (queueLength) {
      var node = queue[shiftIdx];
      var body = node.body;

      queueLength -= 1;
      shiftIdx += 1;
      var differentBody = (body !== sourceBody);
      if (body && differentBody) {
        // If the current node is a leaf node (and it is not source body),
        // calculate the force exerted by the current node on body, and add this
        // amount to body's net force.
        ${t(`d{var} = body.pos.{var} - sourceBody.pos.{var};`,{indent:8})}
        r = Math.sqrt(${t(`d{var} * d{var}`,{join:` + `})});

        if (r === 0) {
          // Poor man's protection against zero distance.
          ${t(`d{var} = (random.nextDouble() - 0.5) / 50;`,{indent:10})}
          r = Math.sqrt(${t(`d{var} * d{var}`,{join:` + `})});
        }

        // This is standard gravitation force calculation but we divide
        // by r^3 to save two operations when normalizing force vector.
        v = gravity * body.mass * sourceBody.mass / (r * r * r);
        ${t(`f{var} += v * d{var};`,{indent:8})}
      } else if (differentBody) {
        // Otherwise, calculate the ratio s / r,  where s is the width of the region
        // represented by the internal node, and r is the distance between the body
        // and the node's center-of-mass
        ${t(`d{var} = node.mass_{var} / node.mass - sourceBody.pos.{var};`,{indent:8})}
        r = Math.sqrt(${t(`d{var} * d{var}`,{join:` + `})});

        if (r === 0) {
          // Sorry about code duplication. I don't want to create many functions
          // right away. Just want to see performance first.
          ${t(`d{var} = (random.nextDouble() - 0.5) / 50;`,{indent:10})}
          r = Math.sqrt(${t(`d{var} * d{var}`,{join:` + `})});
        }
        // If s / r < θ, treat this internal node as a single body, and calculate the
        // force it exerts on sourceBody, and add this amount to sourceBody's net force.
        if ((node.max_${r(0)} - node.min_${r(0)}) / r < theta) {
          // in the if statement above we consider node's width only
          // because the region was made into square during tree creation.
          // Thus there is no difference between using width or height.
          v = gravity * node.mass * sourceBody.mass / (r * r * r);
          ${t(`f{var} += v * d{var};`,{indent:10})}
        } else {
          // Otherwise, run the procedure recursively on each of the current node's children.

          // I intentionally unfolded this loop, to save several CPU cycles.
${d()}
        }
      }
    }

    ${t(`sourceBody.force.{var} += f{var};`,{indent:4})}
  }

  function insertBodies(bodies) {
    ${t(`var {var}min = Number.MAX_VALUE;`,{indent:4})}
    ${t(`var {var}max = Number.MIN_VALUE;`,{indent:4})}
    var i = bodies.length;

    // To reduce quad tree depth we are looking for exact bounding box of all particles.
    while (i--) {
      var pos = bodies[i].pos;
      ${t(`if (pos.{var} < {var}min) {var}min = pos.{var};`,{indent:6})}
      ${t(`if (pos.{var} > {var}max) {var}max = pos.{var};`,{indent:6})}
    }

    // Makes the bounds square.
    var maxSideLength = -Infinity;
    ${t(`if ({var}max - {var}min > maxSideLength) maxSideLength = {var}max - {var}min ;`,{indent:4})}

    currentInCache = 0;
    root = newNode();
    ${t(`root.min_{var} = {var}min;`,{indent:4})}
    ${t(`root.max_{var} = {var}min + maxSideLength;`,{indent:4})}

    i = bodies.length - 1;
    if (i >= 0) {
      root.body = bodies[i];
    }
    while (i--) {
      insert(bodies[i], root);
    }
  }

  function insert(newBody) {
    insertStack.reset();
    insertStack.push(root, newBody);

    while (!insertStack.isEmpty()) {
      var stackItem = insertStack.pop();
      var node = stackItem.node;
      var body = stackItem.body;

      if (!node.body) {
        // This is internal node. Update the total mass of the node and center-of-mass.
        ${t(`var {var} = body.pos.{var};`,{indent:8})}
        node.mass += body.mass;
        ${t(`node.mass_{var} += body.mass * {var};`,{indent:8})}

        // Recursively insert the body in the appropriate quadrant.
        // But first find the appropriate quadrant.
        var quadIdx = 0; // Assume we are in the 0's quad.
        ${t(`var min_{var} = node.min_{var};`,{indent:8})}
        ${t(`var max_{var} = (min_{var} + node.max_{var}) / 2;`,{indent:8})}

${a(8)}

        var child = getChild(node, quadIdx);

        if (!child) {
          // The node is internal but this quadrant is not taken. Add
          // subnode to it.
          child = newNode();
          ${t(`child.min_{var} = min_{var};`,{indent:10})}
          ${t(`child.max_{var} = max_{var};`,{indent:10})}
          child.body = body;

          setChild(node, quadIdx, child);
        } else {
          // continue searching in this quadrant.
          insertStack.push(child, body);
        }
      } else {
        // We are trying to add to the leaf node.
        // We have to convert current leaf into internal node
        // and continue adding two nodes.
        var oldBody = node.body;
        node.body = null; // internal nodes do not cary bodies

        if (isSamePosition(oldBody.pos, body.pos)) {
          // Prevent infinite subdivision by bumping one node
          // anywhere in this quadrant
          var retriesCount = 3;
          do {
            var offset = random.nextDouble();
            ${t(`var d{var} = (node.max_{var} - node.min_{var}) * offset;`,{indent:12})}

            ${t(`oldBody.pos.{var} = node.min_{var} + d{var};`,{indent:12})}
            retriesCount -= 1;
            // Make sure we don't bump it out of the box. If we do, next iteration should fix it
          } while (retriesCount > 0 && isSamePosition(oldBody.pos, body.pos));

          if (retriesCount === 0 && isSamePosition(oldBody.pos, body.pos)) {
            // This is very bad, we ran out of precision.
            // if we do not return from the method we'll get into
            // infinite loop here. So we sacrifice correctness of layout, and keep the app running
            // Next layout iteration should get larger bounding box in the first step and fix this
            return;
          }
        }
        // Next iteration should subdivide node further.
        insertStack.push(node, oldBody);
        insertStack.push(node, body);
      }
    }
  }
}
return createQuadTree;

`;function a(t){let n=[],i=Array(t+1).join(` `);for(let t=0;t<e;++t)n.push(i+`if (${r(t)} > max_${r(t)}) {`),n.push(i+`  quadIdx = quadIdx + ${2**t};`),n.push(i+`  min_${r(t)} = max_${r(t)};`),n.push(i+`  max_${r(t)} = node.max_${r(t)};`),n.push(i+`}`);return n.join(`
`)}function d(){let e=Array(11).join(` `),t=[];for(let n=0;n<i;++n)t.push(e+`if (node.quad${n}) {`),t.push(e+`  queue[pushIdx] = node.quad${n};`),t.push(e+`  queueLength += 1;`),t.push(e+`  pushIdx += 1;`),t.push(e+`}`);return t.join(`
`)}function f(e){let t=[];for(let n=0;n<i;++n)t.push(`${e}quad${n} = null;`);return t.join(`
`)}}function o(e){let t=n(e);return`
  function isSamePosition(point1, point2) {
    ${t(`var d{var} = Math.abs(point1.{var} - point2.{var});`,{indent:2})}
  
    return ${t(`d{var} < 1e-8`,{join:` && `})};
  }  
`}function s(e){var t=2**e;return`
function setChild(node, idx, child) {
  ${n()}
}`;function n(){let e=[];for(let n=0;n<t;++n){let t=n===0?`  `:`  else `;e.push(`${t}if (idx === ${n}) node.quad${n} = child;`)}return e.join(`
`)}}function c(e){return`function getChild(node, idx) {
${t()}
  return null;
}`;function t(){let t=[],n=2**e;for(let e=0;e<n;++e)t.push(`  if (idx === ${e}) return node.quad${e};`);return t.join(`
`)}}function l(e){let t=n(e),r=2**e;return`
function QuadNode() {
  // body stored inside this node. In quad tree only leaf nodes (by construction)
  // contain bodies:
  this.body = null;

  // Child nodes are stored in quads. Each quad is presented by number:
  // 0 | 1
  // -----
  // 2 | 3
${i(`  this.`)}

  // Total mass of current node
  this.mass = 0;

  // Center of mass coordinates
  ${t(`this.mass_{var} = 0;`,{indent:2})}

  // bounding box coordinates
  ${t(`this.min_{var} = 0;`,{indent:2})}
  ${t(`this.max_{var} = 0;`,{indent:2})}
}
`;function i(e){let t=[];for(let n=0;n<r;++n)t.push(`${e}quad${n} = null;`);return t.join(`
`)}}function u(){return`
/**
 * Our implementation of QuadTree is non-recursive to avoid GC hit
 * This data structure represent stack of elements
 * which we are trying to insert into quad tree.
 */
function InsertStack () {
    this.stack = [];
    this.popIdx = 0;
}

InsertStack.prototype = {
    isEmpty: function() {
        return this.popIdx === 0;
    },
    push: function (node, body) {
        var item = this.stack[this.popIdx];
        if (!item) {
            // we are trying to avoid memory pressure: create new element
            // only when absolutely necessary
            this.stack[this.popIdx] = new InsertStackElement(node, body);
        } else {
            item.node = node;
            item.body = body;
        }
        ++this.popIdx;
    },
    pop: function () {
        if (this.popIdx > 0) {
            return this.stack[--this.popIdx];
        }
    },
    reset: function () {
        this.popIdx = 0;
    }
};

function InsertStackElement(node, body) {
    this.node = node; // QuadTree node
    this.body = body; // physical body which needs to be inserted to node
}
`}})),$e=e(((e,t)=>{t.exports=r,t.exports.generateFunctionBody=i;var n=I();function r(e){let t=i(e);return Function(`bodies`,`settings`,`random`,t)}function i(e){let t=n(e);return`
  var boundingBox = {
    ${t(`min_{var}: 0, max_{var}: 0,`,{indent:4})}
  };

  return {
    box: boundingBox,

    update: updateBoundingBox,

    reset: resetBoundingBox,

    getBestNewPosition: function (neighbors) {
      var ${t(`base_{var} = 0`,{join:`, `})};

      if (neighbors.length) {
        for (var i = 0; i < neighbors.length; ++i) {
          let neighborPos = neighbors[i].pos;
          ${t(`base_{var} += neighborPos.{var};`,{indent:10})}
        }

        ${t(`base_{var} /= neighbors.length;`,{indent:8})}
      } else {
        ${t(`base_{var} = (boundingBox.min_{var} + boundingBox.max_{var}) / 2;`,{indent:8})}
      }

      var springLength = settings.springLength;
      return {
        ${t(`{var}: base_{var} + (random.nextDouble() - 0.5) * springLength,`,{indent:8})}
      };
    }
  };

  function updateBoundingBox() {
    var i = bodies.length;
    if (i === 0) return; // No bodies - no borders.

    ${t(`var max_{var} = -Infinity;`,{indent:4})}
    ${t(`var min_{var} = Infinity;`,{indent:4})}

    while(i--) {
      // this is O(n), it could be done faster with quadtree, if we check the root node bounds
      var bodyPos = bodies[i].pos;
      ${t(`if (bodyPos.{var} < min_{var}) min_{var} = bodyPos.{var};`,{indent:6})}
      ${t(`if (bodyPos.{var} > max_{var}) max_{var} = bodyPos.{var};`,{indent:6})}
    }

    ${t(`boundingBox.min_{var} = min_{var};`,{indent:4})}
    ${t(`boundingBox.max_{var} = max_{var};`,{indent:4})}
  }

  function resetBoundingBox() {
    ${t(`boundingBox.min_{var} = boundingBox.max_{var} = 0;`,{indent:4})}
  }
`}})),et=e(((e,t)=>{var n=I();t.exports=r,t.exports.generateCreateDragForceFunctionBody=i;function r(e){let t=i(e);return Function(`options`,t)}function i(e){return`
  if (!Number.isFinite(options.dragCoefficient)) throw new Error('dragCoefficient is not a finite number');

  return {
    update: function(body) {
      ${n(e)(`body.force.{var} -= options.dragCoefficient * body.velocity.{var};`,{indent:6})}
    }
  };
`}})),tt=e(((e,t)=>{var n=I();t.exports=r,t.exports.generateCreateSpringForceFunctionBody=i;function r(e){let t=i(e);return Function(`options`,`random`,t)}function i(e){let t=n(e);return`
  if (!Number.isFinite(options.springCoefficient)) throw new Error('Spring coefficient is not a number');
  if (!Number.isFinite(options.springLength)) throw new Error('Spring length is not a number');

  return {
    /**
     * Updates forces acting on a spring
     */
    update: function (spring) {
      var body1 = spring.from;
      var body2 = spring.to;
      var length = spring.length < 0 ? options.springLength : spring.length;
      ${t(`var d{var} = body2.pos.{var} - body1.pos.{var};`,{indent:6})}
      var r = Math.sqrt(${t(`d{var} * d{var}`,{join:` + `})});

      if (r === 0) {
        ${t(`d{var} = (random.nextDouble() - 0.5) / 50;`,{indent:8})}
        r = Math.sqrt(${t(`d{var} * d{var}`,{join:` + `})});
      }

      var d = r - length;
      var coefficient = ((spring.coefficient > 0) ? spring.coefficient : options.springCoefficient) * d / r;

      ${t(`body1.force.{var} += coefficient * d{var}`,{indent:6})};
      body1.springCount += 1;
      body1.springLength += r;

      ${t(`body2.force.{var} -= coefficient * d{var}`,{indent:6})};
      body2.springCount += 1;
      body2.springLength += r;
    }
  };
`}})),nt=e(((e,t)=>{var n=I();t.exports=r,t.exports.generateIntegratorFunctionBody=i;function r(e){let t=i(e);return Function(`bodies`,`timeStep`,`adaptiveTimeStepWeight`,t)}function i(e){let t=n(e);return`
  var length = bodies.length;
  if (length === 0) return 0;

  ${t(`var d{var} = 0, t{var} = 0;`,{indent:2})}

  for (var i = 0; i < length; ++i) {
    var body = bodies[i];
    if (body.isPinned) continue;

    if (adaptiveTimeStepWeight && body.springCount) {
      timeStep = (adaptiveTimeStepWeight * body.springLength/body.springCount);
    }

    var coeff = timeStep / body.mass;

    ${t(`body.velocity.{var} += coeff * body.force.{var};`,{indent:4})}
    ${t(`var v{var} = body.velocity.{var};`,{indent:4})}
    var v = Math.sqrt(${t(`v{var} * v{var}`,{join:` + `})});

    if (v > 1) {
      // We normalize it so that we move within timeStep range. 
      // for the case when v <= 1 - we let velocity to fade out.
      ${t(`body.velocity.{var} = v{var} / v;`,{indent:6})}
    }

    ${t(`d{var} = timeStep * body.velocity.{var};`,{indent:4})}

    ${t(`body.pos.{var} += d{var};`,{indent:4})}

    ${t(`t{var} += Math.abs(d{var});`,{indent:4})}
  }

  return (${t(`t{var} * t{var}`,{join:` + `})})/length;
`}})),rt=e(((e,t)=>{t.exports=n;function n(e,t,n,r){this.from=e,this.to=t,this.length=n,this.coefficient=r}})),it=e(((e,t)=>{t.exports=n;function n(e,t){var r;if(e||={},t){for(r in t)if(t.hasOwnProperty(r)){var i=e.hasOwnProperty(r),a=typeof t[r];!i||typeof e[r]!==a?e[r]=t[r]:a===`object`&&(e[r]=n(e[r],t[r]))}}return e}})),at=e(((e,t)=>{function n(e){i(e);let t=r(e);return e.on=t.on,e.off=t.off,e.fire=t.fire,e}function r(e){let t=Object.create(null);return{on:function(n,r,i){if(typeof r!=`function`)throw Error(`callback is expected to be a function`);let a=t[n];return a||=t[n]=[],a.push({callback:r,ctx:i}),e},off:function(n,r){if(typeof n>`u`)return t=Object.create(null),e;if(t[n]){if(typeof r!=`function`)delete t[n];else{let e=t[n];for(let t=0;t<e.length;++t)e[t].callback===r&&e.splice(t,1)}}return e},fire:function(n){let r=t[n];if(!r)return e;let i;arguments.length>1&&(i=Array.prototype.slice.call(arguments,1));for(let e=0;e<r.length;++e){let t=r[e];t.callback.apply(t.ctx,i)}return e}}}function i(e){if(!e)throw Error(`Eventify cannot use falsy object as events subject`);let t=[`on`,`fire`,`off`];for(let n=0;n<t.length;++n)if(e.hasOwnProperty(t[n]))throw Error(`Subject cannot be eventified, since it already has property '`+t[n]+`'`)}t.exports=n})),ot=e(((e,t)=>{t.exports=n,t.exports.random=n,t.exports.randomIterator=l;function n(e){return new r(typeof e==`number`?e:+new Date)}function r(e){this.seed=e}r.prototype.next=c,r.prototype.nextDouble=s,r.prototype.uniform=s,r.prototype.gaussian=i,r.prototype.random=s;function i(){var e,t,n;do t=this.nextDouble()*2-1,n=this.nextDouble()*2-1,e=t*t+n*n;while(e>=1||e===0);return t*Math.sqrt(-2*Math.log(e)/e)}r.prototype.levy=a;function a(){var e=3/2,t=(o(1+e)*Math.sin(Math.PI*e/2)/(o((1+e)/2)*e*2**((e-1)/2)))**(1/e);return this.gaussian()*t/Math.abs(this.gaussian())**(1/e)}function o(e){return Math.sqrt(2*Math.PI/e)*(1/Math.E*(e+1/(12*e-1/(10*e))))**e}function s(){var e=this.seed;return e=e+2127912214+(e<<12)|0,e=e^3345072700^e>>>19,e=e+374761393+(e<<5)|0,e=e+3550635116^e<<9,e=e+4251993797+(e<<3)|0,e=e^3042594569^e>>>16,this.seed=e,(e&268435455)/268435456}function c(e){return Math.floor(this.nextDouble()*e)}function l(e,t){var r=t||n();if(typeof r.next!=`function`)throw Error(`customRandom does not match expected API: next() function is missing`);return{forEach:a,shuffle:i};function i(){for(var t=e.length-1,n,i;t>0;--t)n=r.next(t+1),i=e[n],e[n]=e[t],e[t]=i;return e}function a(t){for(var n=e.length-1,i,a;n>0;--n)i=r.next(n+1),a=e[i],e[i]=e[n],e[n]=a,t(a);e.length&&t(e[0])}}})),st=e(((e,t)=>{t.exports=l;var n=Ze(),r=Qe(),i=$e(),a=et(),o=tt(),s=nt(),c={};function l(e){var t=rt(),l=it(),d=at();if(e){if(e.springCoeff!==void 0)throw Error(`springCoeff was renamed to springCoefficient`);if(e.dragCoeff!==void 0)throw Error(`dragCoeff was renamed to dragCoefficient`)}e=l(e,{springLength:10,springCoefficient:.8,gravity:-12,theta:.8,dragCoefficient:.9,timeStep:.5,adaptiveTimeStepWeight:0,dimensions:2,debug:!1});var f=c[e.dimensions];if(!f){var p=e.dimensions;f={Body:n(p,e.debug),createQuadTree:r(p),createBounds:i(p),createDragForce:a(p),createSpringForce:o(p),integrate:s(p)},c[p]=f}var m=f.Body,h=f.createQuadTree,g=f.createBounds,_=f.createDragForce,ee=f.createSpringForce,v=f.integrate,y=e=>new m(e),b=ot().random(42),x=[],S=[],C=h(e,b),w=g(x,e,b),T=ee(e,b),te=_(e),E=0,D=[],O=new Map,k=0;ne(`nbody`,ie),ne(`spring`,N);var A={bodies:x,quadTree:C,springs:S,settings:e,addForce:ne,removeForce:re,getForces:M,step:function(){for(var t=0;t<D.length;++t)D[t](k);var n=v(x,e.timeStep,e.adaptiveTimeStepWeight);return k+=1,n},addBody:function(e){if(!e)throw Error(`Body is required`);return x.push(e),e},addBodyAt:function(e){if(!e)throw Error(`Body position is required`);var t=y(e);return x.push(t),t},removeBody:function(e){if(e){var t=x.indexOf(e);if(!(t<0))return x.splice(t,1),x.length===0&&w.reset(),!0}},addSpring:function(e,n,r,i){if(!e||!n)throw Error(`Cannot add null spring to force simulator`);typeof r!=`number`&&(r=-1);var a=new t(e,n,r,i>=0?i:-1);return S.push(a),a},getTotalMovement:function(){return E},removeSpring:function(e){if(e){var t=S.indexOf(e);if(t>-1)return S.splice(t,1),!0}},getBestNewBodyPosition:function(e){return w.getBestNewPosition(e)},getBBox:j,getBoundingBox:j,invalidateBBox:function(){console.warn("invalidateBBox() is deprecated, bounds always recomputed on `getBBox()` call")},gravity:function(t){return t===void 0?e.gravity:(e.gravity=t,C.options({gravity:t}),this)},theta:function(t){return t===void 0?e.theta:(e.theta=t,C.options({theta:t}),this)},random:b};return u(e,A),d(A),A;function j(){return w.update(),w.box}function ne(e,t){if(O.has(e))throw Error(`Force `+e+` is already added`);O.set(e,t),D.push(t)}function re(e){var t=D.indexOf(O.get(e));t<0||(D.splice(t,1),O.delete(e))}function M(){return O}function ie(){if(x.length!==0){C.insertBodies(x);for(var e=x.length;e--;){var t=x[e];t.isPinned||(t.reset(),C.updateBodyForce(t),te.update(t))}}}function N(){for(var e=S.length;e--;)T.update(S[e])}}function u(e,t){for(var n in e)d(e,t,n)}function d(e,t,n){e.hasOwnProperty(n)&&typeof t[n]!=`function`&&(t[n]=Number.isFinite(e[n])?function(r){if(r!==void 0){if(!Number.isFinite(r))throw Error(`Value of `+n+` should be a valid number.`);return e[n]=r,t}return e[n]}:function(r){return r===void 0?e[n]:(e[n]=r,t)})}})),ct=n(e(((e,t)=>{t.exports=r,t.exports.simulator=st();var n=at();function r(e,t){if(!e)throw Error(`Graph structure cannot be undefined`);var r=(t&&t.createSimulator||st())(t);if(Array.isArray(t))throw Error(`Physics settings is expected to be an object`);var a=e.version>19?O:D;t&&typeof t.nodeMass==`function`&&(a=t.nodeMass);var o=new Map,s={},c=0,l=r.settings.springTransform||i;y(),_();var u=!1,d={step:function(){if(c===0)return f(!0),!0;var e=r.step();d.lastMove=e,d.fire(`step`);var t=e/c<=.01;return f(t),t},getNodePosition:function(e){return E(e).pos},setNodePosition:function(e){var t=E(e);t.setPosition.apply(t,Array.prototype.slice.call(arguments,1))},getLinkPosition:function(e){var t=s[e];if(t)return{from:t.from.pos,to:t.to.pos}},getGraphRect:function(){return r.getBBox()},forEachBody:p,pinNode:function(e,t){var n=E(e.id);n.isPinned=!!t},isNodePinned:function(e){return E(e.id).isPinned},dispose:function(){e.off(`changed`,v),d.fire(`disposed`)},getBody:g,getSpring:h,getForceVectorLength:m,simulator:r,graph:e,lastMove:0};return n(d),d;function f(e){u!==e&&(u=e,ee(e))}function p(e){o.forEach(e)}function m(){var e=0,t=0;return p(function(n){e+=Math.abs(n.force.x),t+=Math.abs(n.force.y)}),Math.sqrt(e*e+t*t)}function h(t,n){var r;if(n===void 0)r=typeof t==`object`?t.id:t;else{var i=e.hasLink(t,n);if(!i)return;r=i.id}return s[r]}function g(e){return o.get(e)}function _(){e.on(`changed`,v)}function ee(e){d.fire(`stable`,e)}function v(t){for(var n=0;n<t.length;++n){var r=t[n];r.changeType===`add`?(r.node&&b(r.node.id),r.link&&S(r.link)):r.changeType===`remove`&&(r.node&&x(r.node),r.link&&C(r.link))}c=e.getNodesCount()}function y(){c=0,e.forEachNode(function(e){b(e.id),c+=1}),e.forEachLink(S)}function b(t){var n=o.get(t);if(!n){var i=e.getNode(t);if(!i)throw Error(`initBody() was called with unknown node id`);var a=i.position;if(!a){var s=w(i);a=r.getBestNewBodyPosition(s)}n=r.addBodyAt(a),n.id=t,o.set(t,n),T(t),te(i)&&(n.isPinned=!0)}}function x(e){var t=e.id,n=o.get(t);n&&(o.delete(t),r.removeBody(n))}function S(e){T(e.fromId),T(e.toId);var t=o.get(e.fromId),n=o.get(e.toId),i=r.addSpring(t,n,e.length);l(e,i),s[e.id]=i}function C(t){var n=s[t.id];if(n){var i=e.getNode(t.fromId),a=e.getNode(t.toId);i&&T(i.id),a&&T(a.id),delete s[t.id],r.removeSpring(n)}}function w(e){var t=[];if(!e.links)return t;for(var n=Math.min(e.links.length,2),r=0;r<n;++r){var i=e.links[r],a=i.fromId===e.id?o.get(i.toId):o.get(i.fromId);a&&a.pos&&t.push(a)}return t}function T(e){var t=o.get(e);if(t.mass=a(e),Number.isNaN(t.mass))throw Error(`Node mass should be a number`)}function te(e){return e&&(e.isPinned||e.data&&e.data.isPinned)}function E(e){var t=o.get(e);return t||=(b(e),o.get(e)),t}function D(t){var n=e.getLinks(t);return n?1+n.length/3:1}function O(t){var n=e.getLinks(t);return n?1+n.size/3:1}}function i(){}}))(),1);function lt(e,t){(t==null||t>e.length)&&(t=e.length);for(var n=0,r=Array(t);n<t;n++)r[n]=e[n];return r}function ut(e){if(Array.isArray(e))return e}function dt(e){if(Array.isArray(e))return lt(e)}function ft(e,t,n){if(typeof e==`function`?e===t:e.has(t))return arguments.length<3?t:n;throw TypeError(`Private element is not present on this object`)}function pt(e,t){if(t.has(e))throw TypeError(`Cannot initialize the same private elements twice on an object`)}function mt(e,t){if(!(e instanceof t))throw TypeError(`Cannot call a class as a function`)}function L(e,t){return e.get(ft(e,t))}function R(e,t,n){pt(e,t),t.set(e,n)}function ht(e,t,n){return e.set(ft(e,t),n),n}function gt(e,t){for(var n=0;n<t.length;n++){var r=t[n];r.enumerable=r.enumerable||!1,r.configurable=!0,`value`in r&&(r.writable=!0),Object.defineProperty(e,Tt(r.key),r)}}function _t(e,t,n){return t&&gt(e.prototype,t),Object.defineProperty(e,"prototype",{writable:!1}),e}function vt(e){if(typeof Symbol<`u`&&e[Symbol.iterator]!=null||e[`@@iterator`]!=null)return Array.from(e)}function yt(e,t){var n=e==null?null:typeof Symbol<`u`&&e[Symbol.iterator]||e[`@@iterator`];if(n!=null){var r,i,a,o,s=[],c=!0,l=!1;try{if(a=(n=n.call(e)).next,t!==0)for(;!(c=(r=a.call(n)).done)&&(s.push(r.value),s.length!==t);c=!0);}catch(e){l=!0,i=e}finally{try{if(!c&&n.return!=null&&(o=n.return(),Object(o)!==o))return}finally{if(l)throw i}}return s}}function bt(){throw TypeError(`Invalid attempt to destructure non-iterable instance.
In order to be iterable, non-array objects must have a [Symbol.iterator]() method.`)}function xt(){throw TypeError(`Invalid attempt to spread non-iterable instance.
In order to be iterable, non-array objects must have a [Symbol.iterator]() method.`)}function St(e,t){return ut(e)||yt(e,t)||Et(e,t)||bt()}function Ct(e){return dt(e)||vt(e)||Et(e)||xt()}function wt(e,t){if(typeof e!=`object`||!e)return e;var n=e[Symbol.toPrimitive];if(n!==void 0){var r=n.call(e,t);if(typeof r!=`object`)return r;throw TypeError(`@@toPrimitive must return a primitive value.`)}return String(e)}function Tt(e){var t=wt(e,`string`);return typeof t==`symbol`?t:t+``}function Et(e,t){if(e){if(typeof e==`string`)return lt(e,t);var n={}.toString.call(e).slice(8,-1);return n===`Object`&&e.constructor&&(n=e.constructor.name),n===`Map`||n===`Set`?Array.from(e):n===`Arguments`||/^(?:Ui|I)nt(?:8|16|32)(?:Clamped)?Array$/.test(n)?lt(e,t):void 0}}var z=new WeakMap,Dt=new WeakMap,B=new WeakMap,Ot=new WeakMap,kt=new WeakMap,At=new WeakMap,jt=function(){function e(){mt(this,e),R(this,z,new Map),R(this,Dt,new Map),R(this,B,function(e){return e}),R(this,Ot,function(){return{}}),R(this,kt,function(){}),R(this,At,function(){})}return _t(e,[{key:`getObj`,value:function(e){return L(z,this).get(L(B,this).call(this,e))}},{key:`getData`,value:function(e){return L(Dt,this).get(e)}},{key:`entries`,value:function(){return Ct(L(Dt,this).entries()).map(function(e){var t=St(e,2),n=t[0];return[t[1],n]})}},{key:`id`,value:function(e){return ht(B,this,_(e)),this}},{key:`onCreateObj`,value:function(e){return ht(Ot,this,e),this}},{key:`onUpdateObj`,value:function(e){return ht(kt,this,e),this}},{key:`onRemoveObj`,value:function(e){return ht(At,this,e),this}},{key:`digest`,value:function(e){var t=this;e.filter(function(e){return!L(z,t).has(L(B,t).call(t,e))}).forEach(function(e){var n=L(Ot,t).call(t,e);L(z,t).set(L(B,t).call(t,e),n),L(Dt,t).set(n,e)});var n=new Map(e.map(function(e){return[L(B,t).call(t,e),e]}));return L(z,this).forEach(function(e,r){n.has(r)?L(kt,t).call(t,e,n.get(r)):(L(At,t).call(t,e,r),L(z,t).delete(r),L(Dt,t).delete(e))}),this}},{key:`clear`,value:function(){return this.digest([]),this}}])}(),Mt=e=>{e instanceof Array?e.forEach(Mt):(e.map&&e.map.dispose(),e.dispose())},Nt=e=>{e.geometry&&e.geometry.dispose(),e.material&&Mt(e.material),e.texture&&e.texture.dispose(),e.children&&e.children.forEach(Nt)},Pt=e=>{for(;e.children.length;){let t=e.children[0];e.remove(t),Nt(t)}},Ft=class extends jt{constructor(e,{dataBindAttr:t=`__data`,objBindAttr:n=`__threeObj`}={}){super(),this.scene=e,this.#e=t,this.#t=n,this.onRemoveObj(()=>{})}onCreateObj(e){return super.onCreateObj(t=>{let n=e(t);return t[this.#t]=n,n[this.#e]=t,this.scene.add(n),n}),this}onRemoveObj(e){return super.onRemoveObj((t,n)=>{let r=super.getData(t);e(t,n),this.scene.remove(t),Nt(t),delete r[this.#t]}),this}scene;#e;#t},It=e=>isNaN(e)?parseInt(y(e).toHex(),16):e,Lt=e=>isNaN(e)?y(e).getAlpha():1,Rt=v(l);function zt(e,t,n){t&&typeof n==`string`&&e.filter(e=>!e[n]).forEach(e=>{e[n]=Rt(t(e))})}function Bt({nodes:e,links:t},n,{nodeFilter:r=()=>!0,onLoopError:i=e=>{throw`Invalid DAG structure! Found cycle in node path: ${e.join(` -> `)}.`}}={}){let a={};e.forEach(e=>a[n(e)]={data:e,out:[],depth:-1,skip:!r(e)}),t.forEach(({source:e,target:t})=>{let r=c(e),i=c(t);if(!a.hasOwnProperty(r))throw`Missing source node with id: ${r}`;if(!a.hasOwnProperty(i))throw`Missing target node with id: ${i}`;let o=a[r],s=a[i];o.out.push(s);function c(e){return typeof e==`object`?n(e):e}});let o=[];return s(Object.values(a)),Object.assign({},...Object.entries(a).filter(([,e])=>!e.skip).map(([e,t])=>({[e]:t.depth})));function s(e,t=[],r=0){for(let a=0,c=e.length;a<c;a++){let c=e[a];if(t.indexOf(c)!==-1){let e=[...t.slice(t.indexOf(c)),c].map(e=>n(e.data));o.some(t=>t.length===e.length&&t.every((t,n)=>t===e[n]))||(o.push(e),i(e))}else r>c.depth&&(c.depth=r,s(c.out,[...t,c],r+ +!c.skip))}}}var V=window.THREE?window.THREE:{Group:Me,Mesh:k,MeshLambertMaterial:N,Color:Te,BufferGeometry:ge,BufferAttribute:he,Matrix4:ce,Vector3:le,SphereGeometry:A,CylinderGeometry:_e,TubeGeometry:ue,ConeGeometry:P,Line:se,LineBasicMaterial:D,QuadraticBezierCurve3:be,CubicBezierCurve3:ve,Box3:ke},Vt={graph:We,forcelayout:ct.default},Ht=2,Ut=new V.BufferGeometry().setAttribute?`setAttribute`:`addAttribute`,Wt=new V.BufferGeometry().applyMatrix4?`applyMatrix4`:`applyMatrix`,Gt=m({props:{jsonUrl:{onChange:function(e,t){e&&!t.fetchingJson&&(t.fetchingJson=!0,t.onLoading(),fetch(e).then(e=>e.json()).then(e=>{t.fetchingJson=!1,t.onFinishLoading(e),this.graphData(e)}))},triggerUpdate:!1},graphData:{default:{nodes:[],links:[]},onChange(e,t){t.engineRunning=!1}},numDimensions:{default:3,onChange(e,t){let n=t.d3ForceLayout.force(`charge`);n&&n.strength(e>2?-60:-30),e<3&&r(t.graphData.nodes,`z`),e<2&&r(t.graphData.nodes,`y`);function r(e,t){e.forEach(e=>{delete e[t],delete e[`v${t}`]})}}},dagMode:{onChange(e,t){!e&&t.forceEngine===`d3`&&(t.graphData.nodes||[]).forEach(e=>e.fx=e.fy=e.fz=void 0)}},dagLevelDistance:{},dagNodeFilter:{default:e=>!0},onDagError:{triggerUpdate:!1},nodeRelSize:{default:4},nodeId:{default:`id`},nodeVal:{default:`val`},nodeResolution:{default:8},nodeColor:{default:`color`},nodeAutoColorBy:{},nodeOpacity:{default:.75},nodeVisibility:{default:!0},nodeThreeObject:{},nodeThreeObjectExtend:{default:!1},nodePositionUpdate:{triggerUpdate:!1},linkSource:{default:`source`},linkTarget:{default:`target`},linkVisibility:{default:!0},linkColor:{default:`color`},linkAutoColorBy:{},linkOpacity:{default:.2},linkWidth:{},linkResolution:{default:6},linkCurvature:{default:0,triggerUpdate:!1},linkCurveRotation:{default:0,triggerUpdate:!1},linkMaterial:{},linkThreeObject:{},linkThreeObjectExtend:{default:!1},linkPositionUpdate:{triggerUpdate:!1},linkDirectionalArrowLength:{default:0},linkDirectionalArrowColor:{},linkDirectionalArrowRelPos:{default:.5,triggerUpdate:!1},linkDirectionalArrowResolution:{default:8},linkDirectionalParticles:{default:0},linkDirectionalParticleSpeed:{default:.01,triggerUpdate:!1},linkDirectionalParticleOffset:{default:0,triggerUpdate:!1},linkDirectionalParticleWidth:{default:.5},linkDirectionalParticleColor:{},linkDirectionalParticleResolution:{default:4},linkDirectionalParticleThreeObject:{},forceEngine:{default:`d3`},d3AlphaMin:{default:0},d3AlphaDecay:{default:.0228,triggerUpdate:!1,onChange(e,t){t.d3ForceLayout.alphaDecay(e)}},d3AlphaTarget:{default:0,triggerUpdate:!1,onChange(e,t){t.d3ForceLayout.alphaTarget(e)}},d3VelocityDecay:{default:.4,triggerUpdate:!1,onChange(e,t){t.d3ForceLayout.velocityDecay(e)}},ngraphPhysics:{default:{timeStep:20,gravity:-1.2,theta:.8,springLength:30,springCoefficient:8e-4,dragCoefficient:.02}},warmupTicks:{default:0,triggerUpdate:!1},cooldownTicks:{default:1/0,triggerUpdate:!1},cooldownTime:{default:15e3,triggerUpdate:!1},onLoading:{default:()=>{},triggerUpdate:!1},onFinishLoading:{default:()=>{},triggerUpdate:!1},onUpdate:{default:()=>{},triggerUpdate:!1},onFinishUpdate:{default:()=>{},triggerUpdate:!1},onEngineTick:{default:()=>{},triggerUpdate:!1},onEngineStop:{default:()=>{},triggerUpdate:!1}},methods:{refresh:function(e){return e._flushObjects=!0,e._rerender(),this},d3Force:function(e,t,n){return n===void 0?e.d3ForceLayout.force(t):(e.d3ForceLayout.force(t,n),this)},d3ReheatSimulation:function(e){return e.d3ForceLayout.alpha(1),this.resetCountdown(),this},resetCountdown:function(e){return e.cntTicks=0,e.startTickTime=new Date,e.engineRunning=!0,this},tickFrame:function(e){let t=e.forceEngine!==`ngraph`;return e.engineRunning&&e.layout&&n(),r(),i(),this;function n(){++e.cntTicks>e.cooldownTicks||new Date-e.startTickTime>e.cooldownTime||t&&e.d3AlphaMin>0&&e.d3ForceLayout.alpha()<e.d3AlphaMin?(e.engineRunning=!1,e.onEngineStop()):(e.layout[t?`tick`:`step`](),e.onEngineTick());let n=_(e.nodeThreeObjectExtend);e.nodeDataMapper.entries().forEach(([r,i])=>{if(!i)return;let a=t?r:e.layout.getNodePosition(r[e.nodeId]),o=n(r);e.nodePositionUpdate&&e.nodePositionUpdate(o?i.children[0]:i,{x:a.x,y:a.y,z:a.z},r)&&!o||(i.position.x=a.x,i.position.y=a.y||0,i.position.z=a.z||0)});let r=_(e.linkWidth),i=_(e.linkCurvature),a=_(e.linkCurveRotation),o=_(e.linkThreeObjectExtend);e.linkDataMapper.entries().forEach(([n,i])=>{if(!i)return;let a=t?n:e.layout.getLinkPosition(e.layout.graph.getLink(n.source,n.target).id),c=a[t?`source`:`from`],l=a[t?`target`:`to`];if(!c||!l||!c.hasOwnProperty(`x`)||!l.hasOwnProperty(`x`))return;s(n);let u=o(n);if(e.linkPositionUpdate&&e.linkPositionUpdate(u?i.children[1]:i,{start:{x:c.x,y:c.y,z:c.z},end:{x:l.x,y:l.y,z:l.z}},n)&&!u)return;let d=n.__curve,f=i.children.length?i.children[0]:i;if(f.type===`Line`){if(d){let e=d.getPoints(30);f.geometry.getAttribute(`position`).array.length!==e.length*3&&f.geometry[Ut](`position`,new V.BufferAttribute(new Float32Array(e.length*3),3)),f.geometry.setFromPoints(e)}else{let e=f.geometry.getAttribute(`position`);e&&e.array&&e.array.length===6||f.geometry[Ut](`position`,e=new V.BufferAttribute(new Float32Array(6),3)),e.array[0]=c.x,e.array[1]=c.y||0,e.array[2]=c.z||0,e.array[3]=l.x,e.array[4]=l.y||0,e.array[5]=l.z||0,e.needsUpdate=!0}f.geometry.computeBoundingSphere()}else if(f.type===`Mesh`){if(d){f.geometry.type.match(/^Tube(Buffer)?Geometry$/)||(f.position.set(0,0,0),f.rotation.set(0,0,0),f.scale.set(1,1,1));let t=Math.ceil(r(n)*10)/10/2,i=new V.TubeGeometry(d,30,t,e.linkResolution,!1);f.geometry.dispose(),f.geometry=i}else{if(!f.geometry.type.match(/^Cylinder(Buffer)?Geometry$/)){let t=Math.ceil(r(n)*10)/10/2,i=new V.CylinderGeometry(t,t,1,e.linkResolution,1,!1);i[Wt](new V.Matrix4().makeTranslation(0,1/2,0)),i[Wt](new V.Matrix4().makeRotationX(Math.PI/2)),f.geometry.dispose(),f.geometry=i}let t=new V.Vector3(c.x,c.y||0,c.z||0),i=new V.Vector3(l.x,l.y||0,l.z||0),a=t.distanceTo(i);f.position.x=t.x,f.position.y=t.y,f.position.z=t.z,f.scale.z=a,f.parent.localToWorld(i),f.lookAt(i)}}});function s(n){let r=t?n:e.layout.getLinkPosition(e.layout.graph.getLink(n.source,n.target).id),o=r[t?`source`:`from`],s=r[t?`target`:`to`];if(!o||!s||!o.hasOwnProperty(`x`)||!s.hasOwnProperty(`x`))return;let c=i(n);if(!c)n.__curve=null;else{let e=new V.Vector3(o.x,o.y||0,o.z||0),t=new V.Vector3(s.x,s.y||0,s.z||0),r=e.distanceTo(t),i,l=a(n);if(r>0){let n=s.x-o.x,r=s.y-o.y||0,a=new V.Vector3().subVectors(t,e),u=a.clone().multiplyScalar(c).cross(n!==0||r!==0?new V.Vector3(0,0,1):new V.Vector3(0,1,0)).applyAxisAngle(a.normalize(),l).add(new V.Vector3().addVectors(e,t).divideScalar(2));i=new V.QuadraticBezierCurve3(e,u,t)}else{let n=c*70,r=-l,a=r+Math.PI/2;i=new V.CubicBezierCurve3(e,new V.Vector3(n*Math.cos(a),n*Math.sin(a),0).add(e),new V.Vector3(n*Math.cos(r),n*Math.sin(r),0).add(e),t)}n.__curve=i}}}function r(){let n=_(e.linkDirectionalArrowRelPos),r=_(e.linkDirectionalArrowLength),i=_(e.nodeVal);e.arrowDataMapper.entries().forEach(([a,o])=>{if(!o)return;let s=t?a:e.layout.getLinkPosition(e.layout.graph.getLink(a.source,a.target).id),c=s[t?`source`:`from`],l=s[t?`target`:`to`];if(!c||!l||!c.hasOwnProperty(`x`)||!l.hasOwnProperty(`x`))return;let u=Math.cbrt(Math.max(0,i(c)||1))*e.nodeRelSize,d=Math.cbrt(Math.max(0,i(l)||1))*e.nodeRelSize,f=r(a),p=n(a),m=a.__curve?e=>a.__curve.getPoint(e):e=>{let t=(e,t,n,r)=>t[e]+(n[e]-t[e])*r||0;return{x:t(`x`,c,l,e),y:t(`y`,c,l,e),z:t(`z`,c,l,e)}},h=a.__curve?a.__curve.getLength():Math.sqrt([`x`,`y`,`z`].map(e=>((l[e]||0)-(c[e]||0))**2).reduce((e,t)=>e+t,0)),g=u+f+(h-u-d-f)*p,_=m(g/h),ee=m((g-f)/h);[`x`,`y`,`z`].forEach(e=>o.position[e]=ee[e]);let v=new V.Vector3(...[`x`,`y`,`z`].map(e=>_[e]));o.parent.localToWorld(v),o.lookAt(v)})}function i(){let n=_(e.linkDirectionalParticleSpeed),r=_(e.linkDirectionalParticleOffset);e.graphData.links.forEach(i=>{let a=e.particlesDataMapper.getObj(i),o=a&&a.children,s=i.__singleHopPhotonsObj&&i.__singleHopPhotonsObj.children;if((!s||!s.length)&&(!o||!o.length))return;let c=t?i:e.layout.getLinkPosition(e.layout.graph.getLink(i.source,i.target).id),l=c[t?`source`:`from`],u=c[t?`target`:`to`];if(!l||!u||!l.hasOwnProperty(`x`)||!u.hasOwnProperty(`x`))return;let d=n(i),f=Math.abs(r(i)),p=i.__curve?e=>i.__curve.getPoint(e):e=>{let t=(e,t,n,r)=>t[e]+(n[e]-t[e])*r||0;return{x:t(`x`,l,u,e),y:t(`y`,l,u,e),z:t(`z`,l,u,e)}};[...o||[],...s||[]].forEach((e,t)=>{let n=e.parent.__linkThreeObjType===`singleHopPhotons`;if(e.hasOwnProperty(`__progressRatio`)||(e.__progressRatio=n?+(d<0):(t+f)/o.length),e.__progressRatio+=d,e.__progressRatio>=1||e.__progressRatio<0){if(!n)e.__progressRatio%=1,e.__progressRatio<0&&e.__progressRatio++;else{e.parent.remove(e),Pt(e);return}}let r=e.__progressRatio,i=p(r);e.geometry.type!==`SphereGeometry`&&e.lookAt(i.x,i.y,i.z),[`x`,`y`,`z`].forEach(t=>e.position[t]=i[t])})})}},emitParticle:function(e,t){if(t&&e.graphData.links.includes(t)){if(!t.__singleHopPhotonsObj){let n=new V.Group;n.__linkThreeObjType=`singleHopPhotons`,t.__singleHopPhotonsObj=n,e.graphScene.add(n)}let n=_(e.linkDirectionalParticleThreeObject)(t);if(n&&e.linkDirectionalParticleThreeObject===n&&(n=n.clone()),!n){let r=_(e.linkDirectionalParticleWidth),i=Math.ceil(r(t)*10)/10/2,a=e.linkDirectionalParticleResolution,o=new V.SphereGeometry(i,a,a),s=_(e.linkColor),c=_(e.linkDirectionalParticleColor)(t)||s(t)||`#f0f0f0`,l=new V.Color(It(c)),u=e.linkOpacity*3,d=new V.MeshLambertMaterial({color:l,transparent:!0,opacity:u});n=new V.Mesh(o,d)}t.__singleHopPhotonsObj.add(n)}return this},getGraphBbox:function(e,t=()=>!0){if(!e.initialised)return null;let n=function e(n){let r=[];if(n.geometry){n.geometry.computeBoundingBox();let e=new V.Box3;e.copy(n.geometry.boundingBox).applyMatrix4(n.matrixWorld),r.push(e)}return r.concat(...(n.children||[]).filter(e=>!e.hasOwnProperty(`__graphObjType`)||e.__graphObjType===`node`&&t(e.__data)).map(e))}(e.graphScene);return n.length?Object.assign(...[`x`,`y`,`z`].map(e=>({[e]:[T(n,t=>t.min[e]),s(n,t=>t.max[e])]}))):null}},stateInit:()=>({d3ForceLayout:g().force(`link`,C()).force(`charge`,u()).force(`center`,d()).force(`dagRadial`,null).stop(),engineRunning:!1}),init(e,t){t.graphScene=e,t.nodeDataMapper=new Ft(e,{objBindAttr:`__threeObj`}),t.linkDataMapper=new Ft(e,{objBindAttr:`__lineObj`}),t.arrowDataMapper=new Ft(e,{objBindAttr:`__arrowObj`}),t.particlesDataMapper=new Ft(e,{objBindAttr:`__photonsObj`})},update(e,t){let n=e=>e.some(e=>t.hasOwnProperty(e));if(e.engineRunning=!1,typeof e.onUpdate==`function`&&e.onUpdate(),e.nodeAutoColorBy!==null&&n([`nodeAutoColorBy`,`graphData`,`nodeColor`])&&zt(e.graphData.nodes,_(e.nodeAutoColorBy),e.nodeColor),e.linkAutoColorBy!==null&&n([`linkAutoColorBy`,`graphData`,`linkColor`])&&zt(e.graphData.links,_(e.linkAutoColorBy),e.linkColor),e._flushObjects||n([`graphData`,`nodeThreeObject`,`nodeThreeObjectExtend`,`nodeVal`,`nodeColor`,`nodeVisibility`,`nodeRelSize`,`nodeResolution`,`nodeOpacity`])){let t=_(e.nodeThreeObject),r=_(e.nodeThreeObjectExtend),i=_(e.nodeVal),a=_(e.nodeColor),o=_(e.nodeVisibility),s={},c={};(e._flushObjects||n([`nodeThreeObject`,`nodeThreeObjectExtend`]))&&e.nodeDataMapper.clear(),e.nodeDataMapper.onCreateObj(n=>{let i=t(n),a=r(n);i&&e.nodeThreeObject===i&&(i=i.clone());let o;return i&&!a?o=i:(o=new V.Mesh,o.__graphDefaultObj=!0,i&&a&&o.add(i)),o.__graphObjType=`node`,o}).onUpdateObj((t,n)=>{if(t.__graphDefaultObj){let r=i(n)||1,o=Math.cbrt(r)*e.nodeRelSize,l=e.nodeResolution;t.geometry.type.match(/^Sphere(Buffer)?Geometry$/)&&t.geometry.parameters.radius===o&&t.geometry.parameters.widthSegments===l||(s.hasOwnProperty(r)||(s[r]=new V.SphereGeometry(o,l,l)),t.geometry.dispose(),t.geometry=s[r]);let u=a(n),d=new V.Color(It(u||`#ffffaa`)),f=e.nodeOpacity*Lt(u);t.material.type===`MeshLambertMaterial`&&t.material.color.equals(d)&&t.material.opacity===f||(c.hasOwnProperty(u)||(c[u]=new V.MeshLambertMaterial({color:d,transparent:!0,opacity:f})),t.material.dispose(),t.material=c[u])}}).digest(e.graphData.nodes.filter(o))}if(e._flushObjects||n([`graphData`,`linkThreeObject`,`linkThreeObjectExtend`,`linkMaterial`,`linkColor`,`linkWidth`,`linkVisibility`,`linkResolution`,`linkOpacity`,`linkDirectionalArrowLength`,`linkDirectionalArrowColor`,`linkDirectionalArrowResolution`,`linkDirectionalParticles`,`linkDirectionalParticleWidth`,`linkDirectionalParticleColor`,`linkDirectionalParticleResolution`,`linkDirectionalParticleThreeObject`])){let r=_(e.linkThreeObject),i=_(e.linkThreeObjectExtend),a=_(e.linkMaterial),o=_(e.linkVisibility),s=_(e.linkColor),c=_(e.linkWidth),l={},u={},d={},f=e.graphData.links.filter(o);if((e._flushObjects||n([`linkThreeObject`,`linkThreeObjectExtend`,`linkWidth`]))&&e.linkDataMapper.clear(),e.linkDataMapper.onRemoveObj(e=>{let t=e.__data&&e.__data.__singleHopPhotonsObj;t&&(t.parent.remove(t),Pt(t),delete e.__data.__singleHopPhotonsObj)}).onCreateObj(t=>{let n=r(t),a=i(t);n&&e.linkThreeObject===n&&(n=n.clone());let o;if(!n||a){if(c(t))o=new V.Mesh;else{let e=new V.BufferGeometry;e[Ut](`position`,new V.BufferAttribute(new Float32Array(6),3)),o=new V.Line(e)}}let s;return n?a?(s=new V.Group,s.__graphDefaultObj=!0,s.add(o),s.add(n)):s=n:(s=o,s.__graphDefaultObj=!0),s.renderOrder=10,s.__graphObjType=`link`,s}).onUpdateObj((t,n)=>{if(t.__graphDefaultObj){let r=t.children.length?t.children[0]:t,i=Math.ceil(c(n)*10)/10,o=!!i;if(o){let t=i/2,n=e.linkResolution;if(!r.geometry.type.match(/^Cylinder(Buffer)?Geometry$/)||r.geometry.parameters.radiusTop!==t||r.geometry.parameters.radialSegments!==n){if(!l.hasOwnProperty(i)){let e=new V.CylinderGeometry(t,t,1,n,1,!1);e[Wt](new V.Matrix4().makeTranslation(0,1/2,0)),e[Wt](new V.Matrix4().makeRotationX(Math.PI/2)),l[i]=e}r.geometry.dispose(),r.geometry=l[i]}}let f=a(n);if(f)r.material=f;else{let t=s(n),i=new V.Color(It(t||`#f0f0f0`)),a=e.linkOpacity*Lt(t),c=o?`MeshLambertMaterial`:`LineBasicMaterial`;if(r.material.type!==c||!r.material.color.equals(i)||r.material.opacity!==a){let e=o?u:d;e.hasOwnProperty(t)||(e[t]=new V[c]({color:i,transparent:a<1,opacity:a,depthWrite:a>=1})),r.material.dispose(),r.material=e[t]}}}}).digest(f),e.linkDirectionalArrowLength||t.hasOwnProperty(`linkDirectionalArrowLength`)){let t=_(e.linkDirectionalArrowLength),n=_(e.linkDirectionalArrowColor);e.arrowDataMapper.onCreateObj(()=>{let e=new V.Mesh(void 0,new V.MeshLambertMaterial({transparent:!0}));return e.__linkThreeObjType=`arrow`,e}).onUpdateObj((r,i)=>{let a=t(i),o=e.linkDirectionalArrowResolution;if(!r.geometry.type.match(/^Cone(Buffer)?Geometry$/)||r.geometry.parameters.height!==a||r.geometry.parameters.radialSegments!==o){let e=new V.ConeGeometry(a*.25,a,o);e.translate(0,a/2,0),e.rotateX(Math.PI/2),r.geometry.dispose(),r.geometry=e}let c=n(i)||s(i)||`#f0f0f0`;r.material.color=new V.Color(It(c)),r.material.opacity=e.linkOpacity*3*Lt(c)}).digest(f.filter(t))}if(e.linkDirectionalParticles||t.hasOwnProperty(`linkDirectionalParticles`)){let t=_(e.linkDirectionalParticles),n=_(e.linkDirectionalParticleWidth),r=_(e.linkDirectionalParticleColor),i=_(e.linkDirectionalParticleThreeObject),a={},o={};e.particlesDataMapper.onCreateObj(()=>{let e=new V.Group;return e.__linkThreeObjType=`photons`,e.__photonDataMapper=new Ft(e),e}).onUpdateObj((c,l)=>{let u=!!c.children.length&&c.children[0],d=i(l),f,p;if(d)f=d.geometry,p=d.material;else{let t=Math.ceil(n(l)*10)/10/2,i=e.linkDirectionalParticleResolution;u&&u.geometry.parameters.radius===t&&u.geometry.parameters.widthSegments===i?f=u.geometry:(o.hasOwnProperty(t)||(o[t]=new V.SphereGeometry(t,i,i)),f=o[t]);let c=r(l)||s(l)||`#f0f0f0`,d=new V.Color(It(c)),m=e.linkOpacity*3;u&&u.material.color.equals(d)&&u.material.opacity===m?p=u.material:(a.hasOwnProperty(c)||(a[c]=new V.MeshLambertMaterial({color:d,transparent:!0,opacity:m})),p=a[c])}u&&(u.geometry!==f&&u.geometry.dispose(),u.material!==p&&u.material.dispose());let m=Math.round(Math.abs(t(l)));c.__photonDataMapper.id(e=>e.idx).onCreateObj(()=>new V.Mesh(f,p)).onUpdateObj(e=>{e.geometry=f,e.material=p}).digest([...Array(m)].map((e,t)=>({idx:t})))}).digest(f.filter(t))}}if(e._flushObjects=!1,n([`graphData`,`nodeId`,`linkSource`,`linkTarget`,`numDimensions`,`forceEngine`,`dagMode`,`dagNodeFilter`,`dagLevelDistance`])){e.engineRunning=!1,e.graphData.links.forEach(t=>{t.source=t[e.linkSource],t.target=t[e.linkTarget]});let n=e.forceEngine!==`ngraph`,r;if(n){(r=e.d3ForceLayout).stop().alpha(1).numDimensions(e.numDimensions).nodes(e.graphData.nodes);let n=e.d3ForceLayout.force(`link`);n&&n.id(t=>t[e.nodeId]).links(e.graphData.links);let i=e.dagMode&&Bt(e.graphData,t=>t[e.nodeId],{nodeFilter:e.dagNodeFilter,onLoopError:e.onDagError||void 0}),a=Math.max(...Object.values(i||[])),o=e.dagLevelDistance||e.graphData.nodes.length/(a||1)*Ht*([`radialin`,`radialout`].indexOf(e.dagMode)===-1?1:.7);if([`lr`,`rl`,`td`,`bu`,`zin`,`zout`].includes(t.dagMode)){let n=[`lr`,`rl`].includes(t.dagMode)?`fx`:[`td`,`bu`].includes(t.dagMode)?`fy`:`fz`;e.graphData.nodes.filter(e.dagNodeFilter).forEach(e=>delete e[n])}if([`lr`,`rl`,`td`,`bu`,`zin`,`zout`].includes(e.dagMode)){let t=[`rl`,`td`,`zout`].includes(e.dagMode),n=n=>(i[n[e.nodeId]]-a/2)*o*(t?-1:1),r=[`lr`,`rl`].includes(e.dagMode)?`fx`:[`td`,`bu`].includes(e.dagMode)?`fy`:`fz`;e.graphData.nodes.filter(e.dagNodeFilter).forEach(e=>e[r]=n(e))}e.d3ForceLayout.force(`dagRadial`,[`radialin`,`radialout`].indexOf(e.dagMode)===-1?null:x(t=>{let n=i[t[e.nodeId]]||-1;return(e.dagMode===`radialin`?a-n:n)*o}).strength(t=>+!!e.dagNodeFilter(t)))}else{let t=Vt.graph();e.graphData.nodes.forEach(n=>{t.addNode(n[e.nodeId])}),e.graphData.links.forEach(e=>{t.addLink(e.source,e.target)}),r=Vt.forcelayout(t,{dimensions:e.numDimensions,...e.ngraphPhysics}),r.graph=t}for(let t=0;t<e.warmupTicks&&!(n&&e.d3AlphaMin>0&&e.d3ForceLayout.alpha()<e.d3AlphaMin);t++)r[n?`tick`:`step`]();e.layout=r,this.resetCountdown()}e.engineRunning=!0,e.onFinishUpdate()}});function Kt(e,t=Object,n=!1){class r extends t{constructor(...t){super(...t),this.__kapsuleInstance=new e(...n?[this]:[],...t)}}let i=e();return i._destructor?.(),Object.keys(i).forEach(e=>r.prototype[e]=function(...t){let n=this.__kapsuleInstance[e](...t);return n===this.__kapsuleInstance?this:n}),r}var qt=Kt(Gt,(window.THREE?window.THREE:{Group:Me}).Group,!0),Jt=class{constructor(){throw Error(`WebGPU rendering is not bundled in Ontology`)}};function H(){return H=Object.assign?Object.assign.bind():function(e){for(var t=1;t<arguments.length;t++){var n=arguments[t];for(var r in n)({}).hasOwnProperty.call(n,r)&&(e[r]=n[r])}return e},H.apply(null,arguments)}function Yt(e){if(e===void 0)throw ReferenceError(`this hasn't been initialised - super() hasn't been called`);return e}function Xt(e,t){return Xt=Object.setPrototypeOf?Object.setPrototypeOf.bind():function(e,t){return e.__proto__=t,e},Xt(e,t)}function Zt(e,t){e.prototype=Object.create(t.prototype),e.prototype.constructor=e,Xt(e,t)}function Qt(e){return Qt=Object.setPrototypeOf?Object.getPrototypeOf.bind():function(e){return e.__proto__||Object.getPrototypeOf(e)},Qt(e)}function $t(e){try{return Function.toString.call(e).indexOf(`[native code]`)!==-1}catch{return typeof e==`function`}}function en(){try{var e=!Boolean.prototype.valueOf.call(Reflect.construct(Boolean,[],function(){}))}catch{}return(en=function(){return!!e})()}function tn(e,t,n){if(en())return Reflect.construct.apply(null,arguments);var r=[null];r.push.apply(r,t);var i=new(e.bind.apply(e,r));return n&&Xt(i,n.prototype),i}function nn(e){var t=typeof Map==`function`?new Map:void 0;return nn=function(e){if(e===null||!$t(e))return e;if(typeof e!=`function`)throw TypeError(`Super expression must either be null or a function`);if(t!==void 0){if(t.has(e))return t.get(e);t.set(e,n)}function n(){return tn(e,arguments,Qt(this).constructor)}return n.prototype=Object.create(e.prototype,{constructor:{value:n,enumerable:!1,writable:!0,configurable:!0}}),Xt(n,e)},nn(e)}var U=function(e){Zt(t,e);function t(t){return Yt(e.call(this,`An error occurred. See https://github.com/styled-components/polished/blob/main/src/internalHelpers/errors.md#`+t+` for more information.`)||this)}return t}(nn(Error));function rn(e){return Math.round(e*255)}function an(e,t,n){return rn(e)+`,`+rn(t)+`,`+rn(n)}function on(e,t,n,r){if(r===void 0&&(r=an),t===0)return r(n,n,n);var i=(e%360+360)%360/60,a=(1-Math.abs(2*n-1))*t,o=a*(1-Math.abs(i%2-1)),s=0,c=0,l=0;i>=0&&i<1?(s=a,c=o):i>=1&&i<2?(s=o,c=a):i>=2&&i<3?(c=a,l=o):i>=3&&i<4?(c=o,l=a):i>=4&&i<5?(s=o,l=a):i>=5&&i<6&&(s=a,l=o);var u=n-a/2,d=s+u,f=c+u,p=l+u;return r(d,f,p)}var sn={aliceblue:`f0f8ff`,antiquewhite:`faebd7`,aqua:`00ffff`,aquamarine:`7fffd4`,azure:`f0ffff`,beige:`f5f5dc`,bisque:`ffe4c4`,black:`000`,blanchedalmond:`ffebcd`,blue:`0000ff`,blueviolet:`8a2be2`,brown:`a52a2a`,burlywood:`deb887`,cadetblue:`5f9ea0`,chartreuse:`7fff00`,chocolate:`d2691e`,coral:`ff7f50`,cornflowerblue:`6495ed`,cornsilk:`fff8dc`,crimson:`dc143c`,cyan:`00ffff`,darkblue:`00008b`,darkcyan:`008b8b`,darkgoldenrod:`b8860b`,darkgray:`a9a9a9`,darkgreen:`006400`,darkgrey:`a9a9a9`,darkkhaki:`bdb76b`,darkmagenta:`8b008b`,darkolivegreen:`556b2f`,darkorange:`ff8c00`,darkorchid:`9932cc`,darkred:`8b0000`,darksalmon:`e9967a`,darkseagreen:`8fbc8f`,darkslateblue:`483d8b`,darkslategray:`2f4f4f`,darkslategrey:`2f4f4f`,darkturquoise:`00ced1`,darkviolet:`9400d3`,deeppink:`ff1493`,deepskyblue:`00bfff`,dimgray:`696969`,dimgrey:`696969`,dodgerblue:`1e90ff`,firebrick:`b22222`,floralwhite:`fffaf0`,forestgreen:`228b22`,fuchsia:`ff00ff`,gainsboro:`dcdcdc`,ghostwhite:`f8f8ff`,gold:`ffd700`,goldenrod:`daa520`,gray:`808080`,green:`008000`,greenyellow:`adff2f`,grey:`808080`,honeydew:`f0fff0`,hotpink:`ff69b4`,indianred:`cd5c5c`,indigo:`4b0082`,ivory:`fffff0`,khaki:`f0e68c`,lavender:`e6e6fa`,lavenderblush:`fff0f5`,lawngreen:`7cfc00`,lemonchiffon:`fffacd`,lightblue:`add8e6`,lightcoral:`f08080`,lightcyan:`e0ffff`,lightgoldenrodyellow:`fafad2`,lightgray:`d3d3d3`,lightgreen:`90ee90`,lightgrey:`d3d3d3`,lightpink:`ffb6c1`,lightsalmon:`ffa07a`,lightseagreen:`20b2aa`,lightskyblue:`87cefa`,lightslategray:`789`,lightslategrey:`789`,lightsteelblue:`b0c4de`,lightyellow:`ffffe0`,lime:`0f0`,limegreen:`32cd32`,linen:`faf0e6`,magenta:`f0f`,maroon:`800000`,mediumaquamarine:`66cdaa`,mediumblue:`0000cd`,mediumorchid:`ba55d3`,mediumpurple:`9370db`,mediumseagreen:`3cb371`,mediumslateblue:`7b68ee`,mediumspringgreen:`00fa9a`,mediumturquoise:`48d1cc`,mediumvioletred:`c71585`,midnightblue:`191970`,mintcream:`f5fffa`,mistyrose:`ffe4e1`,moccasin:`ffe4b5`,navajowhite:`ffdead`,navy:`000080`,oldlace:`fdf5e6`,olive:`808000`,olivedrab:`6b8e23`,orange:`ffa500`,orangered:`ff4500`,orchid:`da70d6`,palegoldenrod:`eee8aa`,palegreen:`98fb98`,paleturquoise:`afeeee`,palevioletred:`db7093`,papayawhip:`ffefd5`,peachpuff:`ffdab9`,peru:`cd853f`,pink:`ffc0cb`,plum:`dda0dd`,powderblue:`b0e0e6`,purple:`800080`,rebeccapurple:`639`,red:`f00`,rosybrown:`bc8f8f`,royalblue:`4169e1`,saddlebrown:`8b4513`,salmon:`fa8072`,sandybrown:`f4a460`,seagreen:`2e8b57`,seashell:`fff5ee`,sienna:`a0522d`,silver:`c0c0c0`,skyblue:`87ceeb`,slateblue:`6a5acd`,slategray:`708090`,slategrey:`708090`,snow:`fffafa`,springgreen:`00ff7f`,steelblue:`4682b4`,tan:`d2b48c`,teal:`008080`,thistle:`d8bfd8`,tomato:`ff6347`,turquoise:`40e0d0`,violet:`ee82ee`,wheat:`f5deb3`,white:`fff`,whitesmoke:`f5f5f5`,yellow:`ff0`,yellowgreen:`9acd32`};function cn(e){if(typeof e!=`string`)return e;var t=e.toLowerCase();return sn[t]?`#`+sn[t]:e}var ln=/^#[a-fA-F0-9]{6}$/,un=/^#[a-fA-F0-9]{8}$/,dn=/^#[a-fA-F0-9]{3}$/,fn=/^#[a-fA-F0-9]{4}$/,pn=/^rgb\(\s*(\d{1,3})\s*(?:,)?\s*(\d{1,3})\s*(?:,)?\s*(\d{1,3})\s*\)$/i,mn=/^rgb(?:a)?\(\s*(\d{1,3})\s*(?:,)?\s*(\d{1,3})\s*(?:,)?\s*(\d{1,3})\s*(?:,|\/)\s*([-+]?\d*[.]?\d+[%]?)\s*\)$/i,hn=/^hsl\(\s*(\d{0,3}[.]?[0-9]+(?:deg)?)\s*(?:,)?\s*(\d{1,3}[.]?[0-9]?)%\s*(?:,)?\s*(\d{1,3}[.]?[0-9]?)%\s*\)$/i,gn=/^hsl(?:a)?\(\s*(\d{0,3}[.]?[0-9]+(?:deg)?)\s*(?:,)?\s*(\d{1,3}[.]?[0-9]?)%\s*(?:,)?\s*(\d{1,3}[.]?[0-9]?)%\s*(?:,|\/)\s*([-+]?\d*[.]?\d+[%]?)\s*\)$/i;function W(e){if(typeof e!=`string`)throw new U(3);var t=cn(e);if(t.match(ln))return{red:parseInt(``+t[1]+t[2],16),green:parseInt(``+t[3]+t[4],16),blue:parseInt(``+t[5]+t[6],16)};if(t.match(un)){var n=parseFloat((parseInt(``+t[7]+t[8],16)/255).toFixed(2));return{red:parseInt(``+t[1]+t[2],16),green:parseInt(``+t[3]+t[4],16),blue:parseInt(``+t[5]+t[6],16),alpha:n}}if(t.match(dn))return{red:parseInt(``+t[1]+t[1],16),green:parseInt(``+t[2]+t[2],16),blue:parseInt(``+t[3]+t[3],16)};if(t.match(fn)){var r=parseFloat((parseInt(``+t[4]+t[4],16)/255).toFixed(2));return{red:parseInt(``+t[1]+t[1],16),green:parseInt(``+t[2]+t[2],16),blue:parseInt(``+t[3]+t[3],16),alpha:r}}var i=pn.exec(t);if(i)return{red:parseInt(``+i[1],10),green:parseInt(``+i[2],10),blue:parseInt(``+i[3],10)};var a=mn.exec(t.substring(0,50));if(a)return{red:parseInt(``+a[1],10),green:parseInt(``+a[2],10),blue:parseInt(``+a[3],10),alpha:parseFloat(``+a[4])>1?parseFloat(``+a[4])/100:parseFloat(``+a[4])};var o=hn.exec(t);if(o){var s=`rgb(`+on(parseInt(``+o[1],10),parseInt(``+o[2],10)/100,parseInt(``+o[3],10)/100)+`)`,c=pn.exec(s);if(!c)throw new U(4,t,s);return{red:parseInt(``+c[1],10),green:parseInt(``+c[2],10),blue:parseInt(``+c[3],10)}}var l=gn.exec(t.substring(0,50));if(l){var u=`rgb(`+on(parseInt(``+l[1],10),parseInt(``+l[2],10)/100,parseInt(``+l[3],10)/100)+`)`,d=pn.exec(u);if(!d)throw new U(4,t,u);return{red:parseInt(``+d[1],10),green:parseInt(``+d[2],10),blue:parseInt(``+d[3],10),alpha:parseFloat(``+l[4])>1?parseFloat(``+l[4])/100:parseFloat(``+l[4])}}throw new U(5)}function _n(e){var t=e.red/255,n=e.green/255,r=e.blue/255,i=Math.max(t,n,r),a=Math.min(t,n,r),o=(i+a)/2;if(i===a)return e.alpha===void 0?{hue:0,saturation:0,lightness:o}:{hue:0,saturation:0,lightness:o,alpha:e.alpha};var s,c=i-a,l=o>.5?c/(2-i-a):c/(i+a);switch(i){case t:s=(n-r)/c+(n<r?6:0);break;case n:s=(r-t)/c+2;break;default:s=(t-n)/c+4}return s*=60,e.alpha===void 0?{hue:s,saturation:l,lightness:o}:{hue:s,saturation:l,lightness:o,alpha:e.alpha}}function G(e){return _n(W(e))}var vn=function(e){return e.length===7&&e[1]===e[2]&&e[3]===e[4]&&e[5]===e[6]?`#`+e[1]+e[3]+e[5]:e};function K(e){var t=e.toString(16);return t.length===1?`0`+t:t}function yn(e){return K(Math.round(e*255))}function bn(e,t,n){return vn(`#`+yn(e)+yn(t)+yn(n))}function xn(e,t,n){return on(e,t,n,bn)}function Sn(e,t,n){if(typeof e==`number`&&typeof t==`number`&&typeof n==`number`)return xn(e,t,n);if(typeof e==`object`&&t===void 0&&n===void 0)return xn(e.hue,e.saturation,e.lightness);throw new U(1)}function Cn(e,t,n,r){if(typeof e==`number`&&typeof t==`number`&&typeof n==`number`&&typeof r==`number`)return r>=1?xn(e,t,n):`rgba(`+on(e,t,n)+`,`+r+`)`;if(typeof e==`object`&&t===void 0&&n===void 0&&r===void 0)return e.alpha>=1?xn(e.hue,e.saturation,e.lightness):`rgba(`+on(e.hue,e.saturation,e.lightness)+`,`+e.alpha+`)`;throw new U(2)}function wn(e,t,n){if(typeof e==`number`&&typeof t==`number`&&typeof n==`number`)return vn(`#`+K(e)+K(t)+K(n));if(typeof e==`object`&&t===void 0&&n===void 0)return vn(`#`+K(e.red)+K(e.green)+K(e.blue));throw new U(6)}function Tn(e,t,n,r){if(typeof e==`string`&&typeof t==`number`){var i=W(e);return`rgba(`+i.red+`,`+i.green+`,`+i.blue+`,`+t+`)`}if(typeof e==`number`&&typeof t==`number`&&typeof n==`number`&&typeof r==`number`)return r>=1?wn(e,t,n):`rgba(`+e+`,`+t+`,`+n+`,`+r+`)`;if(typeof e==`object`&&t===void 0&&n===void 0&&r===void 0)return e.alpha>=1?wn(e.red,e.green,e.blue):`rgba(`+e.red+`,`+e.green+`,`+e.blue+`,`+e.alpha+`)`;throw new U(7)}var En=function(e){return typeof e.red==`number`&&typeof e.green==`number`&&typeof e.blue==`number`&&(typeof e.alpha!=`number`||e.alpha===void 0)},Dn=function(e){return typeof e.red==`number`&&typeof e.green==`number`&&typeof e.blue==`number`&&typeof e.alpha==`number`},On=function(e){return typeof e.hue==`number`&&typeof e.saturation==`number`&&typeof e.lightness==`number`&&(typeof e.alpha!=`number`||e.alpha===void 0)},kn=function(e){return typeof e.hue==`number`&&typeof e.saturation==`number`&&typeof e.lightness==`number`&&typeof e.alpha==`number`};function q(e){if(typeof e!=`object`)throw new U(8);if(Dn(e))return Tn(e);if(En(e))return wn(e);if(kn(e))return Cn(e);if(On(e))return Sn(e);throw new U(8)}function An(e,t,n){return function(){var r=n.concat(Array.prototype.slice.call(arguments));return r.length>=t?e.apply(this,r):An(e,t,r)}}function J(e){return An(e,e.length,[])}function jn(e,t){if(t===`transparent`)return t;var n=G(t);return q(H({},n,{hue:n.hue+parseFloat(e)}))}J(jn);function Y(e,t,n){return Math.max(e,Math.min(t,n))}function Mn(e,t){if(t===`transparent`)return t;var n=G(t);return q(H({},n,{lightness:Y(0,1,n.lightness-parseFloat(e))}))}J(Mn);function Nn(e,t){if(t===`transparent`)return t;var n=G(t);return q(H({},n,{saturation:Y(0,1,n.saturation-parseFloat(e))}))}J(Nn);function Pn(e,t){if(t===`transparent`)return t;var n=G(t);return q(H({},n,{lightness:Y(0,1,n.lightness+parseFloat(e))}))}J(Pn);function Fn(e,t,n){if(t===`transparent`)return n;if(n===`transparent`)return t;if(e===0)return n;var r=W(t),i=H({},r,{alpha:typeof r.alpha==`number`?r.alpha:1}),a=W(n),o=H({},a,{alpha:typeof a.alpha==`number`?a.alpha:1}),s=i.alpha-o.alpha,c=parseFloat(e)*2-1,l=((c*s===-1?c:c+s)/(1+c*s)+1)/2,u=1-l;return Tn({red:Math.floor(i.red*l+o.red*u),green:Math.floor(i.green*l+o.green*u),blue:Math.floor(i.blue*l+o.blue*u),alpha:i.alpha*parseFloat(e)+o.alpha*(1-parseFloat(e))})}var In=J(Fn);function Ln(e,t){if(t===`transparent`)return t;var n=W(t),r=typeof n.alpha==`number`?n.alpha:1;return Tn(H({},n,{alpha:Y(0,1,(r*100+parseFloat(e)*100)/100)}))}var Rn=J(Ln);function zn(e,t){if(t===`transparent`)return t;var n=G(t);return q(H({},n,{saturation:Y(0,1,n.saturation+parseFloat(e))}))}J(zn);function Bn(e,t){return t===`transparent`?t:q(H({},G(t),{hue:parseFloat(e)}))}J(Bn);function Vn(e,t){return t===`transparent`?t:q(H({},G(t),{lightness:parseFloat(e)}))}J(Vn);function Hn(e,t){return t===`transparent`?t:q(H({},G(t),{saturation:parseFloat(e)}))}J(Hn);function Un(e,t){return t===`transparent`?t:In(parseFloat(e),`rgb(0, 0, 0)`,t)}J(Un);function Wn(e,t){return t===`transparent`?t:In(parseFloat(e),`rgb(255, 255, 255)`,t)}J(Wn);function Gn(e,t){if(t===`transparent`)return t;var n=W(t),r=typeof n.alpha==`number`?n.alpha:1;return Tn(H({},n,{alpha:Y(0,1,(r*100-parseFloat(e)*100).toFixed(2)/100)}))}J(Gn);function Kn(e,t){t===void 0&&(t={});var n=t.insertAt;if(typeof document<`u`){var r=document.head||document.getElementsByTagName(`head`)[0],i=document.createElement(`style`);i.type=`text/css`,n===`top`&&r.firstChild?r.insertBefore(i,r.firstChild):r.appendChild(i),i.styleSheet?i.styleSheet.cssText=e:i.appendChild(document.createTextNode(e))}}Kn(`.scene-nav-info {
  position: absolute;
  bottom: 5px;
  width: 100%;
  text-align: center;
  color: slategrey;
  opacity: 0.7;
  font-size: 10px;
  font-family: sans-serif;
  pointer-events: none;
  user-select: none;
}

.scene-container canvas:focus {
  outline: none;
}`);var qn=e=>{e instanceof Array?e.forEach(qn):(e.map&&e.map.dispose(),e.dispose())},Jn=e=>{e.geometry&&e.geometry.dispose(),e.material&&qn(e.material),e.texture&&e.texture.dispose(),e.children&&e.children.forEach(Jn)},Yn=e=>{for(;e.children.length;){let t=e.children[0];e.remove(t),Jn(t)}},X=window.THREE?window.THREE:{WebGLRenderer:me,Scene:ae,PerspectiveCamera:te,Raycaster:M,SRGBColorSpace:ie,TextureLoader:oe,Vector2:j,Vector3:le,Box3:ke,Color:Te,Mesh:k,SphereGeometry:A,MeshBasicMaterial:O,BackSide:1,Timer:Pe},Xn=m({props:{width:{default:window.innerWidth,onChange(e,t,n){isNaN(e)&&(t.width=n)}},height:{default:window.innerHeight,onChange(e,t,n){isNaN(e)&&(t.height=n)}},viewOffset:{default:[0,0]},backgroundColor:{default:`#000011`},backgroundImageUrl:{},onBackgroundImageLoaded:{},showNavInfo:{default:!0},skyRadius:{default:5e4},objects:{default:[]},lights:{default:[]},enablePointerInteraction:{default:!0,onChange(e,t){t.hoverObj=null,t.tooltip&&t.tooltip.content(null)},triggerUpdate:!1},pointerRaycasterThrottleMs:{default:50,triggerUpdate:!1},lineHoverPrecision:{default:1,triggerUpdate:!1},pointsHoverPrecision:{default:1,triggerUpdate:!1},hoverOrderComparator:{triggerUpdate:!1},hoverFilter:{default:()=>!0,triggerUpdate:!1},tooltipContent:{triggerUpdate:!1},hoverDuringDrag:{default:!1,triggerUpdate:!1},clickAfterDrag:{default:!1,triggerUpdate:!1},onHover:{default:()=>{},triggerUpdate:!1},onClick:{default:()=>{},triggerUpdate:!1},onRightClick:{triggerUpdate:!1}},methods:{tick:function(e){if(e.initialised){e.controls.enabled&&e.controls.update&&e.controls.update(Math.min(1,e.timer.update().getDelta())),e.postProcessingComposer?e.postProcessingComposer.render():e.renderer.render(e.scene,e.camera),e.extraRenderers.forEach(t=>t.render(e.scene,e.camera));let t=+new Date;if(e.enablePointerInteraction&&t-e.lastRaycasterCheck>=e.pointerRaycasterThrottleMs){e.lastRaycasterCheck=t;let n=null;if(e.hoverDuringDrag||!e.isPointerDragging){let t=this.intersectingObjects(e.pointerPos.x,e.pointerPos.y);e.hoverOrderComparator&&t.sort((t,n)=>e.hoverOrderComparator(t.object,n.object));let r=t.find(t=>e.hoverFilter(t.object))||null;n=r?r.object:null,e.intersection=r||null}n!==e.hoverObj&&(e.onHover(n,e.hoverObj,e.intersection),e.tooltip.content(n&&_(e.tooltipContent)(n,e.intersection)||null),e.hoverObj=n)}e.tweenGroup.update()}return this},getPointerPos:function(e){let{x:t,y:n}=e.pointerPos;return{x:t,y:n}},cameraPosition:function(e,t,n,r){let i=e.camera;if(t&&e.initialised){let c=t,l=n||{x:0,y:0,z:0};if(e.povPosTween?.end(),e.povTgtTween?.end(),!r)a(c),o(l);else{let t=Object.assign({},i.position),n=s();e.tweenGroup.add(e.povPosTween=new w(t).to(c,r).easing(p.Quadratic.Out).onUpdate(a).onComplete(function(){e.povPosTween=void 0,e.tweenGroup.remove(this)}).start()),e.tweenGroup.add(e.povTgtTween=new w(n).to(l,r/3).easing(p.Quadratic.Out).onUpdate(o).onComplete(function(){e.povTgtTween=void 0,e.tweenGroup.remove(this)}).start())}return this}return Object.assign({},i.position,{lookAt:s()});function a(e){let{x:t,y:n,z:r}=e;t!==void 0&&(i.position.x=t),n!==void 0&&(i.position.y=n),r!==void 0&&(i.position.z=r)}function o(t){let n=new X.Vector3(t.x,t.y,t.z);e.controls.enabled&&e.controls.target?e.controls.target=n:i.lookAt(n)}function s(){return Object.assign(new X.Vector3(0,0,-1e3).applyQuaternion(i.quaternion).add(i.position))}},zoomToFit:function(e,t=0,n=10,r,i){return this.fitToBbox(this.getBbox(r),t,n,i)},fitToBbox:function(e,t,n=0,r=10,i=!1){let a=e.camera;if(t){a.updateMatrixWorld();let o=new X.Vector3,s=new X.Vector3,c=new X.Vector3,l=new X.Vector3;a.getWorldPosition(l),a.getWorldDirection(c),o.crossVectors(c,a.up).normalize(),s.crossVectors(o,c).normalize();let u=(1-r*2/e.height)*a.fov/2*(Math.PI/180),d=Math.atan(Math.tan(u)*a.aspect),f=new X.Vector3((t.x[0]+t.x[1])/2,(t.y[0]+t.y[1])/2,(t.z[0]+t.z[1])/2),p=i?c.clone().multiplyScalar(l.distanceTo(f)).add(l):f,m=Math.max(0,...[new X.Vector3(t.x[0],t.y[0],t.z[0]),new X.Vector3(t.x[0],t.y[0],t.z[1]),new X.Vector3(t.x[0],t.y[1],t.z[0]),new X.Vector3(t.x[0],t.y[1],t.z[1]),new X.Vector3(t.x[1],t.y[0],t.z[0]),new X.Vector3(t.x[1],t.y[0],t.z[1]),new X.Vector3(t.x[1],t.y[1],t.z[0]),new X.Vector3(t.x[1],t.y[1],t.z[1])].map(e=>{let t=e.clone().sub(p);return Math.max(Math.abs(t.dot(s))/Math.tan(u),Math.abs(t.dot(o))/Math.tan(d))-t.dot(c)})),h=c.clone().negate(),g={x:p.x+h.x*m,y:p.y+h.y*m,z:p.z+h.z*m};this.cameraPosition(g,p,n)}return this},getBbox:function(e,t=()=>!0){let n=new X.Box3,r=e.objects.filter(t);return r.length?(r.forEach(e=>n.expandByObject(e)),Object.assign(...[`x`,`y`,`z`].map(e=>({[e]:[n.min[e],n.max[e]]})))):null},getScreenCoords:function(e,t,n,r){let i=new X.Vector3(t,n,r);return i.project(this.camera()),{x:(i.x+1)*e.width/2,y:-(i.y-1)*e.height/2}},getSceneCoords:function(e,t,n,r=0){let i=new X.Vector2(t/e.width*2-1,-(n/e.height)*2+1),a=new X.Raycaster;return a.setFromCamera(i,e.camera),Object.assign({},a.ray.at(r,new X.Vector3))},intersectingObjects:function(e,t,n){let r=new X.Vector2(t/e.width*2-1,-(n/e.height)*2+1),i=new X.Raycaster;return i.params.Line.threshold=e.lineHoverPrecision,i.params.Points.threshold=e.pointsHoverPrecision,i.setFromCamera(r,e.camera),i.intersectObjects(e.objects,!0)},renderer:e=>e.renderer,scene:e=>e.scene,camera:e=>e.camera,postProcessingComposer:e=>e.postProcessingComposer,controls:e=>e.controls,tbControls:e=>e.controls,_destructor:function(e){Yn(e.scene),e.controls?.dispose(),e.renderer?.dispose(),e.postProcessingComposer?.dispose()}},stateInit:()=>({scene:new X.Scene,camera:new X.PerspectiveCamera,timer:new X.Timer,tweenGroup:new c,lastRaycasterCheck:0}),init(e,t,{controlType:n=`trackball`,useWebGPU:r=!1,rendererConfig:i={},extraRenderers:a=[],waitForLoadComplete:o=!0}={}){e.innerHTML=``,e.appendChild(t.container=document.createElement(`div`)),t.container.className=`scene-container`,t.container.style.position=`relative`,t.container.appendChild(t.navInfo=document.createElement(`div`)),t.navInfo.className=`scene-nav-info`,t.navInfo.textContent={orbit:`Left-click: rotate, Mouse-wheel/middle-click: zoom, Right-click: pan`,trackball:`Left-click: rotate, Mouse-wheel/middle-click: zoom, Right-click: pan`,fly:`WASD: move, R|F: up | down, Q|E: roll, up|down: pitch, left|right: yaw`}[n]||``,t.navInfo.style.display=t.showNavInfo?null:`none`,t.tooltip=new f(t.container),t.pointerPos=new X.Vector2,t.pointerPos.x=-2,t.pointerPos.y=-2,[`pointermove`,`pointerdown`].forEach(e=>t.container.addEventListener(e,n=>{if(e===`pointerdown`&&(t.isPointerPressed=!0),!t.isPointerDragging&&n.type===`pointermove`&&(n.pressure>0||t.isPointerPressed)&&(n.pointerType===`mouse`||n.movementX===void 0||[n.movementX,n.movementY].some(e=>Math.abs(e)>1))&&(t.isPointerDragging=!0),t.enablePointerInteraction){let e=r(t.container);t.pointerPos.x=n.pageX-e.left,t.pointerPos.y=n.pageY-e.top}function r(e){let t=e.getBoundingClientRect(),n=window.pageXOffset||document.documentElement.scrollLeft,r=window.pageYOffset||document.documentElement.scrollTop;return{top:t.top+r,left:t.left+n}}},{passive:!0})),t.container.addEventListener(`pointerup`,e=>{t.isPointerPressed&&(t.isPointerPressed=!1,!(t.isPointerDragging&&(t.isPointerDragging=!1,!t.clickAfterDrag))&&requestAnimationFrame(()=>{e.button===0&&t.onClick(t.hoverObj||null,e,t.intersection),e.button===2&&t.onRightClick&&t.onRightClick(t.hoverObj||null,e,t.intersection)}))},{passive:!0,capture:!0}),t.container.addEventListener(`contextmenu`,e=>{t.onRightClick&&e.preventDefault()}),t.renderer=new(r?Jt:X.WebGLRenderer)(Object.assign({antialias:!0,alpha:!0},i)),t.renderer.setPixelRatio(Math.min(2,window.devicePixelRatio)),t.container.appendChild(t.renderer.domElement),t.extraRenderers=a,t.extraRenderers.forEach(e=>{e.domElement.style.position=`absolute`,e.domElement.style.top=`0px`,e.domElement.style.pointerEvents=`none`,t.container.appendChild(e.domElement)}),t.postProcessingComposer=new Ee(t.renderer),t.postProcessingComposer.addPass(new Ce(t.scene,t.camera)),t.controls=new{trackball:we,orbit:fe,fly:ye}[n](t.camera,t.renderer.domElement),n===`fly`&&(t.controls.movementSpeed=300,t.controls.rollSpeed=Math.PI/6,t.controls.dragToLook=!0),(n===`trackball`||n===`orbit`)&&(t.controls.minDistance=.1,t.controls.maxDistance=t.skyRadius,t.controls.addEventListener(`start`,()=>{t.controlsEngaged=!0}),t.controls.addEventListener(`change`,()=>{t.controlsEngaged&&(t.controlsDragging=!0)}),t.controls.addEventListener(`end`,()=>{t.controlsEngaged=!1,t.controlsDragging=!1})),[t.renderer,t.postProcessingComposer,...t.extraRenderers].forEach(e=>e.setSize(t.width,t.height)),t.camera.aspect=t.width/t.height,t.camera.updateProjectionMatrix(),t.camera.position.z=1e3,t.scene.add(t.skysphere=new X.Mesh),t.skysphere.visible=!1,t.loadComplete=t.scene.visible=!o,window.scene=t.scene},update(e,t){if(e.width&&e.height&&(t.hasOwnProperty(`width`)||t.hasOwnProperty(`height`))){let t=e.width,n=e.height;e.container.style.width=`${t}px`,e.container.style.height=`${n}px`,[e.renderer,e.postProcessingComposer,...e.extraRenderers].forEach(e=>e.setSize(t,n)),e.camera.aspect=t/n;let r=e.viewOffset.slice(0,2);r.some(e=>e)&&e.camera.setViewOffset(t,n,...r,t,n),e.camera.updateProjectionMatrix()}if(t.hasOwnProperty(`viewOffset`)){let t=e.width,n=e.height,r=e.viewOffset.slice(0,2);r.some(e=>e)?e.camera.setViewOffset(t,n,...r,t,n):e.camera.clearViewOffset()}if(t.hasOwnProperty(`skyRadius`)&&e.skyRadius&&(e.controls.hasOwnProperty(`maxDistance`)&&t.skyRadius&&(e.controls.maxDistance=Math.min(e.controls.maxDistance,e.skyRadius)),e.camera.far=e.skyRadius*2.5,e.camera.updateProjectionMatrix(),e.skysphere.geometry=new X.SphereGeometry(e.skyRadius)),t.hasOwnProperty(`backgroundColor`)){let t=W(e.backgroundColor).alpha;t===void 0&&(t=1),e.renderer.setClearColor(new X.Color(Rn(1,e.backgroundColor)),t)}t.hasOwnProperty(`backgroundImageUrl`)&&(e.backgroundImageUrl?new X.TextureLoader().load(e.backgroundImageUrl,t=>{t.colorSpace=X.SRGBColorSpace,e.skysphere.material=new X.MeshBasicMaterial({map:t,side:X.BackSide}),e.skysphere.visible=!0,e.onBackgroundImageLoaded&&setTimeout(e.onBackgroundImageLoaded),!e.loadComplete&&n()}):(e.skysphere.visible=!1,e.skysphere.material.map=null,!e.loadComplete&&n())),t.hasOwnProperty(`showNavInfo`)&&(e.navInfo.style.display=e.showNavInfo?null:`none`),t.hasOwnProperty(`lights`)&&((t.lights||[]).forEach(t=>e.scene.remove(t)),e.lights.forEach(t=>e.scene.add(t))),t.hasOwnProperty(`objects`)&&((t.objects||[]).forEach(t=>e.scene.remove(t)),e.objects.forEach(t=>e.scene.add(t)));function n(){e.loadComplete=e.scene.visible=!0}}});function Zn(e,t){t===void 0&&(t={});var n=t.insertAt;if(typeof document<`u`){var r=document.head||document.getElementsByTagName(`head`)[0],i=document.createElement(`style`);i.type=`text/css`,n===`top`&&r.firstChild?r.insertBefore(i,r.firstChild):r.appendChild(i),i.styleSheet?i.styleSheet.cssText=e:i.appendChild(document.createTextNode(e))}}Zn(`.graph-info-msg {
  top: 50%;
  width: 100%;
  text-align: center;
  color: lavender;
  opacity: 0.7;
  font-size: 22px;
  position: absolute;
  font-family: Sans-serif;
}

.scene-container .clickable {
  cursor: pointer;
}

.scene-container .grabbable {
  cursor: move;
  cursor: grab;
  cursor: -moz-grab;
  cursor: -webkit-grab;
}

.scene-container .grabbable:active {
  cursor: grabbing;
  cursor: -moz-grabbing;
  cursor: -webkit-grabbing;
}`);function Qn(e,t){let n=new t;return n._destructor&&n._destructor(),{linkProp:function(t){return{default:n[t](),onChange(n,r){r[e][t](n)},triggerUpdate:!1}},linkMethod:function(t){return function(n,...r){let i=n[e],a=i[t](...r);return a===i?this:a}}}}var $n=window.THREE?window.THREE:{AmbientLight:Se,DirectionalLight:de,REVISION:`186`},er=170,tr=Qn(`forceGraph`,qt),nr=Object.assign(...`jsonUrl.graphData.numDimensions.dagMode.dagLevelDistance.dagNodeFilter.onDagError.nodeRelSize.nodeId.nodeVal.nodeResolution.nodeColor.nodeAutoColorBy.nodeOpacity.nodeVisibility.nodeThreeObject.nodeThreeObjectExtend.nodePositionUpdate.linkSource.linkTarget.linkVisibility.linkColor.linkAutoColorBy.linkOpacity.linkWidth.linkResolution.linkCurvature.linkCurveRotation.linkMaterial.linkThreeObject.linkThreeObjectExtend.linkPositionUpdate.linkDirectionalArrowLength.linkDirectionalArrowColor.linkDirectionalArrowRelPos.linkDirectionalArrowResolution.linkDirectionalParticles.linkDirectionalParticleSpeed.linkDirectionalParticleOffset.linkDirectionalParticleWidth.linkDirectionalParticleColor.linkDirectionalParticleResolution.linkDirectionalParticleThreeObject.forceEngine.d3AlphaDecay.d3VelocityDecay.d3AlphaMin.ngraphPhysics.warmupTicks.cooldownTicks.cooldownTime.onEngineTick.onEngineStop`.split(`.`).map(e=>({[e]:tr.linkProp(e)}))),rr=Object.assign(...[`refresh`,`getGraphBbox`,`d3Force`,`d3ReheatSimulation`,`emitParticle`].map(e=>({[e]:tr.linkMethod(e)}))),ir=Qn(`renderObjs`,Xn),ar=Object.assign(...[`width`,`height`,`backgroundColor`,`showNavInfo`,`enablePointerInteraction`].map(e=>({[e]:ir.linkProp(e)}))),or=Object.assign(...[`lights`,`cameraPosition`,`postProcessingComposer`].map(e=>({[e]:ir.linkMethod(e)})),{graph2ScreenCoords:ir.linkMethod(`getScreenCoords`),screen2GraphCoords:ir.linkMethod(`getSceneCoords`)}),sr=m({props:{nodeLabel:{default:`name`,triggerUpdate:!1},linkLabel:{default:`name`,triggerUpdate:!1},linkHoverPrecision:{default:1,onChange:(e,t)=>t.renderObjs.lineHoverPrecision(e),triggerUpdate:!1},enableNavigationControls:{default:!0,onChange(e,t){let n=t.renderObjs.controls();n&&(n.enabled=e,e&&n.domElement&&n.domElement.dispatchEvent(new PointerEvent(`pointerup`)))},triggerUpdate:!1},enableNodeDrag:{default:!0,triggerUpdate:!1},onNodeDrag:{default:()=>{},triggerUpdate:!1},onNodeDragEnd:{default:()=>{},triggerUpdate:!1},onNodeClick:{triggerUpdate:!1},onNodeRightClick:{triggerUpdate:!1},onNodeHover:{triggerUpdate:!1},onLinkClick:{triggerUpdate:!1},onLinkRightClick:{triggerUpdate:!1},onLinkHover:{triggerUpdate:!1},onBackgroundClick:{triggerUpdate:!1},onBackgroundRightClick:{triggerUpdate:!1},showPointerCursor:{default:!0,triggerUpdate:!1},...nr,...ar},methods:{zoomToFit:function(e,t,n,...r){return e.renderObjs.fitToBbox(e.forceGraph.getGraphBbox(...r),t,n),this},pauseAnimation:function(e){return e.animationFrameRequestId!==null&&(cancelAnimationFrame(e.animationFrameRequestId),e.animationFrameRequestId=null),this},resumeAnimation:function(e){return e.animationFrameRequestId===null&&this._animationCycle(),this},_animationCycle(e){e.enablePointerInteraction&&(this.renderer().domElement.style.cursor=null),e.forceGraph.tickFrame(),e.renderObjs.tick(),e.animationFrameRequestId=requestAnimationFrame(this._animationCycle)},scene:e=>e.renderObjs.scene(),camera:e=>e.renderObjs.camera(),renderer:e=>e.renderObjs.renderer(),controls:e=>e.renderObjs.controls(),_destructor:function(e){this.pauseAnimation(),this.graphData({nodes:[],links:[]}),e.forceGraph._destructor?.(),e.renderObjs._destructor()},...rr,...or},stateInit:({controlType:e,rendererConfig:t,extraRenderers:n})=>{let r=new qt;return{forceGraph:r,renderObjs:Xn({controlType:e,rendererConfig:t,extraRenderers:n}).objects([r]).lights([new $n.AmbientLight(13421772,Math.PI),new $n.DirectionalLight(16777215,.6*Math.PI)])}},init:function(e,t){e.innerHTML=``,e.appendChild(t.container=document.createElement(`div`)),t.container.style.position=`relative`;let n=document.createElement(`div`);t.container.appendChild(n),t.renderObjs(n);let r=t.renderObjs.camera(),i=t.renderObjs.renderer(),a=t.renderObjs.controls();a.enabled=!!t.enableNavigationControls,t.lastSetCameraZ=r.position.z;let o;t.container.appendChild(o=document.createElement(`div`)),o.className=`graph-info-msg`,o.textContent=``,t.forceGraph.onLoading(()=>{o.textContent=`Loading...`}).onFinishLoading(()=>{o.textContent=``}).onUpdate(()=>{t.graphData=t.forceGraph.graphData(),r.position.x===0&&r.position.y===0&&r.position.z===t.lastSetCameraZ&&t.graphData.nodes.length&&(r.lookAt(t.forceGraph.position),t.lastSetCameraZ=r.position.z=Math.cbrt(t.graphData.nodes.length)*er)}).onFinishUpdate(()=>{if(t._dragControls){let e=t.graphData.nodes.find(e=>e.__initialFixedPos&&!e.__disposeControlsAfterDrag);e?e.__disposeControlsAfterDrag=!0:t._dragControls.dispose(),t._dragControls=void 0}if(t.enableNodeDrag&&t.enablePointerInteraction&&t.forceEngine===`d3`){let e=t._dragControls=new De(t.graphData.nodes.map(e=>e.__threeObj).filter(e=>e),r,i.domElement);e.addEventListener(`dragstart`,function(e){let t=Z(e.object);if(!t)return;a.enabled=!1,e.object.__initialPos=e.object.position.clone(),e.object.__prevPos=e.object.position.clone();let n=t.__data;!n.__initialFixedPos&&(n.__initialFixedPos={fx:n.fx,fy:n.fy,fz:n.fz}),!n.__initialPos&&(n.__initialPos={x:n.x,y:n.y,z:n.z}),[`x`,`y`,`z`].forEach(e=>n[`f${e}`]=n[e]),i.domElement.classList.add(`grabbable`)}),e.addEventListener(`drag`,function(e){let n=Z(e.object);if(!n)return;if(!e.object.hasOwnProperty(`__graphObjType`)){let t=e.object.__initialPos,r=e.object.__prevPos,i=e.object.position;n.position.add(i.clone().sub(r)),r.copy(i),i.copy(t)}let r=n.__data,i=n.position,a={x:i.x-r.x,y:i.y-r.y,z:i.z-r.z};[`x`,`y`,`z`].forEach(e=>r[`f${e}`]=r[e]=i[e]),t.forceGraph.d3AlphaTarget(.3).resetCountdown(),r.__dragged=!0,t.onNodeDrag(r,a)}),e.addEventListener(`dragend`,function(n){let r=Z(n.object);if(!r)return;delete n.object.__initialPos,delete n.object.__prevPos;let o=r.__data;o.__disposeControlsAfterDrag&&(e.dispose(),delete o.__disposeControlsAfterDrag);let s=o.__initialFixedPos,c=o.__initialPos,l={x:c.x-o.x,y:c.y-o.y,z:c.z-o.z};s&&([`x`,`y`,`z`].forEach(e=>{let t=`f${e}`;s[t]===void 0&&delete o[t]}),delete o.__initialFixedPos,delete o.__initialPos,o.__dragged&&(delete o.__dragged,t.onNodeDragEnd(o,l))),t.forceGraph.d3AlphaTarget(0).resetCountdown(),t.enableNavigationControls&&(a.enabled=!0,a._status&&a._onPointerCancel?.(),a.domElement&&a.domElement.ownerDocument&&a.domElement.ownerDocument.dispatchEvent(new PointerEvent(`pointerup`,{pointerType:`touch`}))),i.domElement.classList.remove(`grabbable`)})}}),$n.REVISION<155&&(t.renderObjs.renderer().useLegacyLights=!1),t.renderObjs.hoverOrderComparator((e,t)=>{let n=Z(e);if(!n)return 1;let r=Z(t);if(!r)return-1;let i=e=>e.__graphObjType===`node`;return i(r)-i(n)}).tooltipContent(e=>{let n=Z(e);return n&&_(t[`${n.__graphObjType}Label`])(n.__data)||``}).hoverDuringDrag(!1).onHover(e=>{let n=Z(e);if(n!==t.hoverObj){let e=t.hoverObj?t.hoverObj.__graphObjType:null,r=t.hoverObj?t.hoverObj.__data:null,a=n?n.__graphObjType:null,o=n?n.__data:null;if(e&&e!==a){let n=t[`on${e===`node`?`Node`:`Link`}Hover`];n&&n(null,r)}if(a){let n=t[`on${a===`node`?`Node`:`Link`}Hover`];n&&n(o,e===a?r:null)}i.domElement.classList[(n&&t[`on${a===`node`?`Node`:`Link`}Click`]||!n&&t.onBackgroundClick)&&_(t.showPointerCursor)(o)?`add`:`remove`](`clickable`),t.hoverObj=n}}).clickAfterDrag(!1).onClick((e,n)=>{let r=Z(e);if(r){let e=t[`on${r.__graphObjType===`node`?`Node`:`Link`}Click`];e&&e(r.__data,n)}else t.onBackgroundClick&&t.onBackgroundClick(n)}).onRightClick((e,n)=>{let r=Z(e);if(r){let e=t[`on${r.__graphObjType===`node`?`Node`:`Link`}RightClick`];e&&e(r.__data,n)}else t.onBackgroundRightClick&&t.onBackgroundRightClick(n)}),this._animationCycle()}});function Z(e){let t=e;for(;t&&!t.hasOwnProperty(`__graphObjType`);)t=t.parent;return t}var Q=n(h(),1),cr={width:Q.default.number,height:Q.default.number,graphData:Q.default.shape({nodes:Q.default.arrayOf(Q.default.object).isRequired,links:Q.default.arrayOf(Q.default.object).isRequired}),backgroundColor:Q.default.string,nodeRelSize:Q.default.number,nodeId:Q.default.string,nodeLabel:Q.default.oneOfType([Q.default.string,Q.default.func]),nodeVal:Q.default.oneOfType([Q.default.number,Q.default.string,Q.default.func]),nodeVisibility:Q.default.oneOfType([Q.default.bool,Q.default.string,Q.default.func]),nodeColor:Q.default.oneOfType([Q.default.string,Q.default.func]),nodeAutoColorBy:Q.default.oneOfType([Q.default.string,Q.default.func]),onNodeHover:Q.default.func,onNodeClick:Q.default.func,linkSource:Q.default.string,linkTarget:Q.default.string,linkLabel:Q.default.oneOfType([Q.default.string,Q.default.func]),linkVisibility:Q.default.oneOfType([Q.default.bool,Q.default.string,Q.default.func]),linkColor:Q.default.oneOfType([Q.default.string,Q.default.func]),linkAutoColorBy:Q.default.oneOfType([Q.default.string,Q.default.func]),linkWidth:Q.default.oneOfType([Q.default.number,Q.default.string,Q.default.func]),linkCurvature:Q.default.oneOfType([Q.default.number,Q.default.string,Q.default.func]),linkDirectionalArrowLength:Q.default.oneOfType([Q.default.number,Q.default.string,Q.default.func]),linkDirectionalArrowColor:Q.default.oneOfType([Q.default.string,Q.default.func]),linkDirectionalArrowRelPos:Q.default.oneOfType([Q.default.number,Q.default.string,Q.default.func]),linkDirectionalParticles:Q.default.oneOfType([Q.default.number,Q.default.string,Q.default.func]),linkDirectionalParticleSpeed:Q.default.oneOfType([Q.default.number,Q.default.string,Q.default.func]),linkDirectionalParticleOffset:Q.default.oneOfType([Q.default.number,Q.default.string,Q.default.func]),linkDirectionalParticleWidth:Q.default.oneOfType([Q.default.number,Q.default.string,Q.default.func]),linkDirectionalParticleColor:Q.default.oneOfType([Q.default.string,Q.default.func]),onLinkHover:Q.default.func,onLinkClick:Q.default.func,dagMode:Q.default.oneOf([`td`,`bu`,`lr`,`rl`,`zin`,`zout`,`radialin`,`radialout`]),dagLevelDistance:Q.default.number,dagNodeFilter:Q.default.func,onDagError:Q.default.func,d3AlphaMin:Q.default.number,d3AlphaDecay:Q.default.number,d3VelocityDecay:Q.default.number,warmupTicks:Q.default.number,cooldownTicks:Q.default.number,cooldownTime:Q.default.number,onEngineTick:Q.default.func,onEngineStop:Q.default.func,getGraphBbox:Q.default.func},lr={zoomToFit:Q.default.func,onNodeRightClick:Q.default.func,onNodeDrag:Q.default.func,onNodeDragEnd:Q.default.func,onLinkRightClick:Q.default.func,linkHoverPrecision:Q.default.number,onBackgroundClick:Q.default.func,onBackgroundRightClick:Q.default.func,showPointerCursor:Q.default.oneOfType([Q.default.bool,Q.default.func]),enablePointerInteraction:Q.default.bool,enableNodeDrag:Q.default.bool},ur={showNavInfo:Q.default.bool,nodeOpacity:Q.default.number,nodeResolution:Q.default.number,nodeThreeObject:Q.default.oneOfType([Q.default.object,Q.default.string,Q.default.func]),nodeThreeObjectExtend:Q.default.oneOfType([Q.default.bool,Q.default.string,Q.default.func]),nodePositionUpdate:Q.default.func,linkOpacity:Q.default.number,linkResolution:Q.default.number,linkCurveRotation:Q.default.oneOfType([Q.default.number,Q.default.string,Q.default.func]),linkMaterial:Q.default.oneOfType([Q.default.object,Q.default.string,Q.default.func]),linkThreeObject:Q.default.oneOfType([Q.default.object,Q.default.string,Q.default.func]),linkThreeObjectExtend:Q.default.oneOfType([Q.default.bool,Q.default.string,Q.default.func]),linkPositionUpdate:Q.default.func,linkDirectionalArrowResolution:Q.default.number,linkDirectionalParticleResolution:Q.default.number,linkDirectionalParticleThreeObject:Q.default.oneOfType([Q.default.object,Q.default.string,Q.default.func]),forceEngine:Q.default.oneOf([`d3`,`ngraph`]),ngraphPhysics:Q.default.object,numDimensions:Q.default.oneOf([1,2,3])};Object.assign({},cr,lr,{linkLineDash:Q.default.oneOfType([Q.default.arrayOf(Q.default.number),Q.default.string,Q.default.func]),nodeCanvasObjectMode:Q.default.oneOfType([Q.default.string,Q.default.func]),nodeCanvasObject:Q.default.func,nodePointerAreaPaint:Q.default.func,linkCanvasObjectMode:Q.default.oneOfType([Q.default.string,Q.default.func]),linkCanvasObject:Q.default.func,linkPointerAreaPaint:Q.default.func,linkDirectionalParticleCanvasObject:Q.default.func,autoPauseRedraw:Q.default.bool,minZoom:Q.default.number,maxZoom:Q.default.number,enableZoomInteraction:Q.default.oneOfType([Q.default.bool,Q.default.func]),enablePanInteraction:Q.default.oneOfType([Q.default.bool,Q.default.func]),onZoom:Q.default.func,onZoomEnd:Q.default.func,onRenderFramePre:Q.default.func,onRenderFramePost:Q.default.func});var dr=Object.assign({},cr,lr,ur,{enableNavigationControls:Q.default.bool,controlType:Q.default.oneOf([`trackball`,`orbit`,`fly`]),rendererConfig:Q.default.object,extraRenderers:Q.default.arrayOf(Q.default.shape({render:Q.default.func.isRequired}))});Object.assign({},cr,ur,{nodeDesc:Q.default.oneOfType([Q.default.string,Q.default.func]),linkDesc:Q.default.oneOfType([Q.default.string,Q.default.func])}),Object.assign({},cr,ur,{markerAttrs:Q.default.object,yOffset:Q.default.number,glScale:Q.default.number});var fr=o(sr,{methodNames:[`emitParticle`,`d3Force`,`d3ReheatSimulation`,`stopAnimation`,`pauseAnimation`,`resumeAnimation`,`cameraPosition`,`zoomToFit`,`getGraphBbox`,`screen2GraphCoords`,`graph2ScreenCoords`,`postProcessingComposer`,`lights`,`scene`,`camera`,`renderer`,`controls`,`refresh`],initPropNames:[`controlType`,`rendererConfig`,`extraRenderers`]});fr.displayName=`ForceGraph3D`,fr.propTypes=dr;var pr=25*Math.PI/180,$=15*Math.PI/180;function mr(e,t){if(!(t>0))return 1;let n=e/t;return Math.min(1,Math.max(0,(1.3-n)/.4))}function hr(e,t,n){let r={x:(e.x[0]+e.x[1])/2,y:(e.y[0]+e.y[1])/2,z:(e.z[0]+e.z[1])/2},i=Math.max(20,.5*Math.hypot(e.x[1]-e.x[0],e.y[1]-e.y[0],e.z[1]-e.z[0])),a=t*Math.PI/180,o=2*Math.atan(Math.tan(a/2)*n),s=i/Math.sin(Math.min(a,o)/2)*.9;return{center:r,radius:i,position:{x:r.x+s*Math.cos($)*Math.sin(pr),y:r.y+s*Math.sin($),z:r.z+s*Math.cos($)*Math.cos(pr)}}}var gr=t(),_r=4,vr=.6;function yr(e,t,n){for(let r of e){let e=r.__lineObj;if(r.style!==`dashed`||!e?.material)continue;let[i,a]=Be(r),o=!t||t.has(i)&&t.has(a),s=e.material;s.color.set(o?r.color??Le.related:n),s.opacity=o?.9:.25}}function br(e,t,n){for(let r of e){let e=t.get(r.id);if(!e)continue;let i=!n.active||n.active.has(r.id);e.mesh.material.color.set(i?r.color:n.dim),e.mesh.material.opacity=i?.95:.35;let a=Math.cbrt(r.val)*_r;e.mesh.scale.setScalar(a),e.ring&&(e.ring.scale.setScalar(a),e.ring.material.opacity=i?.95:.3),e.holder.position.set(0,a+6,0);let o=r.id===n.hoverId||r.id===n.selectedId;e.label.userData.forced=o,e.label.visible=o||(n.active&&n.selectedId?n.active.has(r.id):r.labelled&&i),e.label.color=n.text}}function xr({nodes:e,links:t,width:n,height:a,dark:o,selectedId:s,active:c,autoRotate:l,showGround:u,onNodeClick:d,onBackgroundClick:f,handleRef:p}){let m=(0,F.useRef)(void 0),h=(0,F.useRef)(new Map),g=(0,F.useRef)(e),_=(0,F.useRef)(0),v=(0,F.useRef)(null),[y,x]=(0,F.useState)(null),[C,w]=(0,F.useState)(!1),[T,te]=(0,F.useState)(0),D=(0,F.useMemo)(()=>({nodes:e,links:t}),[e,t]),{background:j,dim:M,link:N,text:ae}=ze(o?`dark`:`light`);(0,F.useEffect)(()=>{g.current=e},[e]);let ce=(0,F.useCallback)(e=>{let t=m.current;if(!t)return;let r=t.getGraphBbox();if(!r)return;let i=hr(r,t.camera().fov??50,n/Math.max(1,a));t.cameraPosition(i.position,i.center,e),te(Date.now())},[n,a]),ue=(0,F.useRef)(()=>{});(0,F.useImperativeHandle)(p,()=>({focus(e){ue.current(),ue.current=ee(()=>g.current.find(t=>t.id===e),e=>{let t=m.current;if(!t)return;let n={x:e.x??0,y:e.y??0,z:e.z??0},r=140+Math.cbrt(e.val)*_r*4;t.cameraPosition({x:n.x+r*Math.cos($)*Math.sin(pr),y:n.y+r*Math.sin($),z:n.z+r*Math.cos($)*Math.cos(pr)},n,1200)})},reset(){ce(800)}}),[ce]),(0,F.useEffect)(()=>()=>ue.current(),[]),(0,F.useEffect)(()=>{let e=m.current;if(!e)return;let t=new de(16777215,.9*Math.PI);t.position.set(.7,1.1,.9);let n=new de(12375295,.45*Math.PI);n.position.set(-.8,-.3,-1),e.lights([new Se(16777215,.4*Math.PI),t,n]);let r=e.scene(),i=new Ne(ze().background,.0025);r.fog=i;let a=e.controls();return a.enableDamping=!0,a.dampingFactor=.08,r.onBeforeRender=(e,t,n)=>{let r=n.position.distanceTo(a.target);_.current=r,r>0&&(i.density=vr/r)},b(e,3),()=>{r.onBeforeRender=()=>{},r.fog=null}},[]),(0,F.useEffect)(()=>{let e=m.current?.scene().fog;e&&(e.color=new Te(j))},[j]);let fe=(0,F.useRef)(!1),me=(0,F.useCallback)(()=>{fe.current||(fe.current=!0,ce(900),w(!0),window.setTimeout(()=>w(!1),3900))},[ce]);(0,F.useEffect)(()=>{let e=m.current?.controls();e&&(e.autoRotate=l||C,e.autoRotateSpeed=1.2)},[l,C]),(0,F.useEffect)(()=>{let e=m.current;if(!e||!T)return;let t=e.scene();if(v.current&&=(t.remove(v.current),v.current.geometry.dispose(),v.current.material.dispose(),null),!u)return;let n=e.getGraphBbox();if(!n)return;let r=Math.max(n.x[1]-n.x[0],n.z[1]-n.z[0],200)*1.8,[i,a]=ze(o?`dark`:`light`).grid,s=new pe(r,24,i,a),c=s.material;c.transparent=!0,c.opacity=o?.35:.5,c.depthWrite=!1,s.position.set((n.x[0]+n.x[1])/2,n.y[0]-25,(n.z[0]+n.z[1])/2),s.raycast=()=>{},t.add(s),v.current=s},[u,o,T]);let he=(0,F.useMemo)(()=>({active:c,dim:M,text:ae,hoverId:y,selectedId:s}),[c,M,ae,y,s]),_e=(0,F.useRef)(he);(0,F.useEffect)(()=>{_e.current=he,br(e,h.current,he)},[e,he]);let ve=(0,F.useCallback)(e=>{let t=new xe({color:e.color,roughness:.5,metalness:.1,transparent:!0,opacity:.95}),n=new k(new A(1,20,14),t),a=new Oe(e.label,7,ze().text);a.fontFace=Ie,a.backgroundColor=!1,a.material.depthWrite=!1,a.material.transparent=!0,a.material.fog=!1;let o=new le,s=new Me;a.onBeforeRender=(e,t,n)=>{a.getWorldPosition(o);let r=n.position.distanceTo(o),i=_.current;a.material.opacity=a.userData.forced?1:mr(r,i),i>0&&s.scale.setScalar(Math.min(1.6,Math.max(.6,r/i)))},s.add(a);let c=new Me;c.add(n,s);let l=null;e.ring&&(l=new k(new E(1.55,.14,8,40),new O({color:Fe,transparent:!0,opacity:.95})),l.onBeforeRender=(e,t,n)=>{l.quaternion.copy(n.quaternion)},l.raycast=()=>{},c.add(l));let u=r(e.human_verified);if(u){let e=document.documentElement.classList.contains(`dark`)?`dark`:`light`,t=new oe().load(i(u,{blue:Re(e,`blue-700`),background:ze(e).background,gray:Re(e,`gray-700`)}));t.colorSpace=ie;let r=new ne(new re({map:t,depthWrite:!1,transparent:!0,fog:!1}));r.scale.setScalar(1.1),r.center.set(-.35,-.35),r.raycast=()=>{},r.userData.seal=!0,n.add(r)}return h.current.set(e.id,{group:c,mesh:n,holder:s,label:a,ring:l}),br([e],h.current,_e.current),c},[]),ye=(0,F.useCallback)(e=>{if(e.style!==`dashed`)return null;let t=new ge;t.setAttribute(`position`,new Ae(new Float32Array(6),3));let n=new je({color:e.color??Le.related,dashSize:2.5,gapSize:1.8,transparent:!0,opacity:.9});return new se(t,n)},[]),be=(0,F.useCallback)((e,{start:t,end:n},r)=>{if(r.style!==`dashed`)return!1;let i=e,a=i.geometry.getAttribute(`position`);return a.setXYZ(0,t.x,t.y,t.z),a.setXYZ(1,n.x,n.y,n.z),a.needsUpdate=!0,i.geometry.computeBoundingSphere(),i.computeLineDistances(),!0},[]);(0,F.useEffect)(()=>{yr(t,c,M)},[t,c,M]),(0,F.useEffect)(()=>{let e=()=>{document.hidden?m.current?.pauseAnimation():m.current?.resumeAnimation()};return document.addEventListener(`visibilitychange`,e),()=>document.removeEventListener(`visibilitychange`,e)},[]);let P=(0,F.useCallback)(e=>{if(!c)return!0;let[t,n]=Be(e);return c.has(t)&&c.has(n)},[c]),Ce=(0,F.useCallback)(e=>P(e)?e.color??N:M,[P,N,M]),we=(0,F.useCallback)(e=>c&&s&&P(e)?1.2:e.style===`evidence`?.3:.6,[c,s,P]),Ee=(0,F.useCallback)(e=>P(e)?N:M,[P,N,M]),De=(0,F.useCallback)(e=>S(e.label),[]),ke=(0,F.useCallback)(e=>S(e.label),[]),Pe=(0,F.useCallback)(e=>e.style===`arrow`?4:0,[]),Ve=(0,F.useCallback)(e=>e.particles,[]),He=(0,F.useCallback)(e=>e.color??N,[N]),Ue=(0,F.useCallback)(e=>x(e?.id??null),[]),We=(0,F.useCallback)((e,t)=>d(e,t),[d]);return(0,gr.jsx)(fr,{ref:m,graphData:D,width:n,height:a,backgroundColor:j,showNavInfo:!1,controlType:`orbit`,nodeId:`id`,nodeVal:`val`,nodeRelSize:_r,nodeLabel:De,nodeThreeObject:ve,linkColor:Ce,linkOpacity:.6,linkWidth:we,linkLabel:ke,linkThreeObject:ye,linkThreeObjectExtend:!1,linkPositionUpdate:be,linkDirectionalArrowLength:Pe,linkDirectionalArrowRelPos:1,linkDirectionalArrowColor:Ee,linkDirectionalParticles:Ve,linkDirectionalParticleWidth:1.6,linkDirectionalParticleSpeed:.006,linkDirectionalParticleColor:He,warmupTicks:60,cooldownTicks:200,cooldownTime:6e3,onEngineStop:me,onNodeClick:We,onNodeHover:Ue,onBackgroundClick:f})}export{xr as default};