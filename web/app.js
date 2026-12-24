const $=id=>document.getElementById(id);
const session=localStorage;
let token=session.getItem("twiggyToken"), busy=false, profile, tracking=new Set();
const diets={veg:"Vegetarian",jain:"Jain",nonveg:"Non-vegetarian",eggetarian:"Eggetarian"};
function node(tag,text,cls){
  const n=document.createElement(tag); n.textContent=text;
  if(cls)n.className=cls;
  return n;
}
function button(label,action,cls){
  const b=node("button",label,cls); b.type="button"; b.dataset.ask=action; return b;
}
async function api(path,body,method=body?"POST":"GET"){
  const res=await fetch("/api/"+path,{method,headers:{"Content-Type":"application/json",Authorization:"Bearer "+token},body:body?JSON.stringify(body):undefined});
  const data=await res.json();
  if(!res.ok)throw Object.assign(new Error(typeof data.detail==="string"?data.detail:data.detail?.[0]?.msg||"Please retry."),{status:res.status});
  return data;
}
function say(text,who="bot"){
  $("intro").hidden=true;
  const msg=node("div","",who);
  if(who==="bot")msg.append(node("strong","✳ Genie"));
  msg.append(node("div",text));
  $("feed").append(msg);bottom();return msg;
}
function bottom(){$("feed").scrollTop=$("feed").scrollHeight}
function showCart(cart){
  const bag=$("bag");bag.replaceChildren();$("clear").hidden=!cart.items.length;
  if(!cart.items.length){
    bag.innerHTML='<div class="empty"><svg width="74" height="76" viewBox="0 0 74 76" fill="none" stroke="#254f40" stroke-width="2.3" stroke-linejoin="round" stroke-linecap="round"><path d="M14 24h46l6 40H8Z" fill="#eff7d9"/><path d="M26 30V17a11 11 0 0 1 22 0v13M27 42v2m20-2v2m-15 4q5 6 10 0"/></svg><b>Nothing in your bag yet</b><p>Ask Genie to add a dish.</p></div>';
    return;
  }
  bag.append(node("p",cart.restaurant));
  for(const d of cart.items){
    const item=node("div","","item"),row=node("div","","row");
    item.append(node("b",d.name),node("p",d.veg_type+" · Spice "+d.spice_level+"/5 · ★ "+d.rating),node("p","Listed allergens · "+(d.allergens.join(", ")||"None")));
    const controls=node("span",""); 
    for(const delta of [-1,1]){
      const b=node("button",delta<0?"−":"+");
      b.setAttribute("aria-label",(delta<0?"Decrease ":"Increase ")+d.name);
      b.onclick=()=>ask("Set "+d.id+" to "+(d.quantity+delta));
      controls.append(b);
      if(delta<0)controls.append(" "+d.quantity+" ");
    }
    row.append(controls,node("b","₹"+d.price*d.quantity));item.append(row);bag.append(item);
  }
  const total=node("div","","row");total.append(node("b","Total"),node("b","₹"+cart.total));
  bag.append(total,node("p",cart.eta_minutes+" min · "+cart.address),button("Review bag","preview","primary"));
}
function showOrders(orders){
  const el=$("history");el.replaceChildren();
  if(!orders.length)el.append(node("p","Your orders will appear here."));
  orders.slice(0,4).forEach(o=>{
    const item=node("div","","item");
    item.append(node("b",o.restaurant+" · ₹"+o.total),node("p",o.status.replaceAll("_"," ")+" · "+o.order_id.slice(-5)));
    if(["PLACED","ACCEPTED"].includes(o.status))item.append(button("Cancel order","Cancel order "+o.order_id,"link"));
    el.append(item);
    if(!["DELIVERED","CANCELLED"].includes(o.status)&&!tracking.has(o.order_id))watch(o.order_id);
  });
}
async function watch(id){
  tracking.add(id);
  try{
    const res=await fetch("/api/orders/"+id+"/events",{headers:{Authorization:"Bearer "+token}});
    if(!res.ok)throw new Error();
    let buf="",first=true;
    const stream=res.body.pipeThrough(new TextDecoderStream()).getReader();
    while(true){
      const {done,value}=await stream.read(); if(done)break;
      buf+=value;
      const chunks=buf.split("\n\n");buf=chunks.pop();
      for(const chunk of chunks){
        const o=JSON.parse(chunk.slice(6));
        if(!first){say(o.restaurant+" · "+o.status.toLowerCase().replaceAll("_"," "));showOrders(await api("orders"))}
        first=false;
      }
    }
  }catch{say("Live updates paused. Ask me to track your order.")}
  finally{tracking.delete(id)}
}
async function refresh(){
  const [p,cart,orders]=await Promise.all([api("profile"),api("cart"),api("orders")]);
  profile=p;$("location").textContent="⌖ "+p.city+" ▾";
  $("prefs").textContent=[diets[p.diet],p.allergens.length?"Excludes "+p.allergens.join(", "):"No exclusions",p.budget?"₹"+p.budget+" limit":"No budget set"].join(" · ");
  showCart(cart);showOrders(orders);
  if(!$("intro").hidden)await suggestByTime();
}
async function suggestByTime(){
  const hour=Number(new Intl.DateTimeFormat("en-GB",{timeZone:"Asia/Kolkata",hour:"2-digit",hourCycle:"h23"}).format(new Date()));
  const [label,wish]=hour>=5&&hour<11?["Breakfast picks","South Indian"]:
    hour>=11&&hour<16?["Lunch picks","Healthy"]:
    hour>=16&&hour<19?["Evening snacks","Street Food"]:
    hour>=19&&hour<23?["Dinner picks","North Indian"]:["Late-night picks","Healthy"];
  const result=await api("search",{});
  const options=result.restaurants;
  const cuisine=options.find(r=>r.cuisine===wish)?.cuisine||options[0]?.cuisine;
  const b=$("timely");
  if(cuisine){
    b.replaceChildren(node("b",label),"Explore "+cuisine+" dishes");
    b.dataset.ask="Show me "+cuisine+" options";
  }else{
    b.replaceChildren(node("b","No matches"),"Edit your preferences");
    delete b.dataset.ask;
    b.onclick=()=>$("edit").click();
    return;
  }
  b.onclick=null;
}
async function ask(text){
  if(busy||!text.trim())return;
  $("chat").scrollIntoView({block:"nearest"});
  busy=true;$("send").disabled=true;
  document.querySelectorAll("#feed button").forEach(b=>b.disabled=true);
  say(text,"user");const wait=say("Checking…");
  try{
    const data=await api("chat",{text});wait.remove();
    const m=say(data.message);
    data.options?.forEach((d,i)=>m.append(button(d.quantity+" × "+d.name+" · ₹"+d.price*d.quantity+" · "+d.eta_minutes+" min · "+d.restaurant,"option "+(i+1))));
    if(["preview","reconfirm"].includes(data.action))m.append(button(data.action==="preview"?"Yes, place order":"Yes, confirm again","yes"),button("No, keep editing","no"));
    if(data.trace.length){
      const log=node("details","");log.append(node("summary",data.trace.length+(data.trace.length===1?" tool call · ":" tool calls · ")+data.mode),node("div",data.trace.join(" → ")));m.append(log);
    }
    await refresh();
  }catch(e){wait.remove();say(e.message)}
  finally{busy=false;$("send").disabled=false;bottom();$("text").focus({preventScroll:true})}
}
$("compose").onsubmit=e=>{e.preventDefault();if(!busy){ask($("text").value);$("text").value=""}};
document.addEventListener("click",e=>{
  const b=e.target.closest("[data-ask]");if(b)ask(b.dataset.ask);
  if(e.target.classList.contains("close"))e.target.closest("dialog").close();
});
$("clear").onclick=()=>ask("clear bag");
for(const name of ["peanut","tree_nut","dairy","egg","shellfish","soy","gluten"]){
  const label=node("label",""),input=node("input","");input.type="checkbox";input.name="allergens";input.value=name;
  label.append(input," "+name.replace("_"," "));$("allergies").append(label);
}
$("location").onclick=$("edit").onclick=()=>{
  if(!profile)return;
  const form=$("profileForm");
  for(const key of ["city","address","diet","budget","lat","lng"])form.elements[key].value=profile[key]??"";
  for(const check of form.elements.allergens)check.checked=profile.allergens.includes(check.value);
  form.querySelector(".error").textContent="";$("settings").showModal();
};
$("profileForm").onsubmit=async e=>{
  e.preventDefault();const form=e.target,f=new FormData(form),p=Object.fromEntries(f);
  for(const k of ["budget","lat","lng"])p[k]=p[k]?Number(p[k]):null;
  p.allergens=f.getAll("allergens");
  try{await api("profile",p,"PUT");await refresh();$("settings").close();document.querySelectorAll("#ideas button").forEach(b=>b.disabled=false)}
  catch(err){form.querySelector(".error").textContent=err.message}
};
function save(t){token=t;session.setItem("twiggyToken",t)}
$("account").onclick=async()=>{
  if(!session.getItem("twiggyUser"))return $("login").showModal();
  await api("logout",{});session.removeItem("twiggyUser");session.removeItem("twiggyToken");location.reload();
};
$("authForm").onsubmit=async e=>{
  e.preventDefault();
  try{
    const r=await api(e.submitter.value,Object.fromEntries(new FormData(e.target)));
    save(r.token);session.setItem("twiggyUser","1");location.reload();
  }catch(err){e.target.querySelector(".error").textContent=err.message}
};
async function start(){
  if(!token)save((await api("eval/token",{city:"Bengaluru",diet:"veg"})).token);
  $("account").textContent=session.getItem("twiggyUser")?"Sign out":"Sign in";
  try{await refresh()}catch(e){
    if(e.status!==401)throw e;
    session.removeItem("twiggyUser");session.removeItem("twiggyToken");token=null;await start();
  }
}
$("jump").onclick=()=>document.querySelector("aside").scrollIntoView({behavior:"smooth"});
start().catch(e=>say(e.message));

