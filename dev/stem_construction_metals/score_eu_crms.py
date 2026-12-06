"""Score EU CRM product boundaries, calendar series and refinery controls."""

import argparse
import json
from pathlib import Path
import re
import os
import subprocess
from tempfile import TemporaryDirectory

import bw2data as bd
from bw2calc import LCA
from edges.utils import get_flow_matrix_positions
import numpy as np
import pandas as pd
from scipy import sparse
import yaml

from dev.stem_construction_metals.score_lifecycle import EVENT, MAPPING, RUN, load_demands
from dev.stem_construction_metals.vehicle_pack_hardware import PackHardware

PHASES=['construction','maintenance','end_of_life']
RESOURCE = ('Barium','Bismuth','Feldspar','Fluorspar','Helium','Phosphate rock','Lutetium','Erbium','Thulium','Ytterbium',
            'Ruthenium','Scandium','Vanadium','Arsenic','Hafnium','Europium','Gadolinium','Samarium','Gallium','Holmium','Terbium')
PRODUCT = {
    "Feldspar": (r"^feldspar$", None),
    "Fluorspar": (r"^fluorspar, 97%( purity)?$", None),
    "Helium purified": (r"^helium$", None),
    "Phosphate rock beneficiated": (r"^phosphate rock, beneficiated$", None),
    "Hard coal entering coke production": (r"^hard coal$", r"^coke production(,|$)"),
    "Baryte as barite product": (r"^barite$",None),
    "Titanium metal named products": (r"^titanium(, (sponge|metal))?$",None),
    "Titanium dioxide named products": (r"^titanium dioxide(,.*)?$",None),
    "Natural graphite in graphite anode": (r"^natural graphite, coated$",r"^anode production, graphite, for Li-ion battery"),
    "Synthetic graphite in graphite anode": (r"^synthetic graphite, battery grade$",r"^anode production, graphite, for Li-ion battery"),
    "White phosphorus product": (r"^phosphorus, white, liquid$",None),
    "Bauxite": (r"^bauxite(, (gross weight|unprocessed))?$", None),
    "Metallurgical alumina": (r"^(alumina, metallurgical|aluminium oxide, metallurgical)$", None),
    "Non-metallurgical alumina": (r"^(alumina, non-metallurgical|aluminium oxide, non-metallurgical)$", None),
    "Primary aluminium": (r"^aluminium, primary(,.*)?$", None),
    "Cast aluminium alloy": (r"^aluminium, cast alloy(,.*)?$", None),
    "Wrought aluminium alloy": (r"^aluminium, wrought alloy(,.*)?$", None),
    "Boric acid": (r"^boric acid(,.*)?$", None),
    "Boron oxide": (r"^boron oxide(,.*)?$", None),
    "Borax": (r"^borax(,.*)?$", None),
    "Silicon metal": (r"^silicon(, (metal|metallurgical grade|solar grade|electronic grade))?$", None),
    "Magnesium metal": (r"^magnesium(, metal)?$", None),
    "B3 magnet": (r"^permanent magnet, neodymium-iron-boron, b3 grade$", None),
    "Nickel sulfate total": (r"^nickel sul(?:f|ph)ate(,.*)?$",None),
    "Nickel sulfate to direct cathode chains": (r"^nickel sul(?:f|ph)ate(,.*)?$",r"^(?:NMC[0-9]+|NCA) hydroxide production, for Li-ion battery"),
}
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--scenarios', nargs='+', type=int, default=[3, 4, 1, 2])
args = parser.parse_args()
solver = os.environ['CRM_SOLVER_PYTHON']
root = args.output
root.mkdir(parents=True, exist_ok=True)
catalogue=json.loads((RUN/'brightway/databases.json').read_text())
bd.projects.set_current(catalogue['project'],writable=False)
methods = {m['name']: m['environmental flow'] for m in yaml.safe_load(MAPPING.read_text())}

def scheduled(scenario):
    rows = load_demands(scenario)
    rows,_,_=PackHardware().apply(rows,EVENT)
    delta=pd.read_parquet(RUN/'material_corrections'/f'{scenario}_corrections.parquet')
    rows = pd.concat([rows,delta[rows.columns]],ignore_index=True)
    rows = rows.loc[rows.included & rows.is_linked]
    bio=rows.loc[rows.is_biosphere]
    plan = pd.read_csv(RUN/'maintenance/lifecycle/scores'/f'{scenario}_linear/interpolation_weights.csv.gz')
    keys=['inventory_database','code','event_year']
    linked=rows.loc[~rows.is_biosphere].merge(plan[[*keys,'lower_database','lower_code','upper_database','upper_code','upper_weight']],
                                                       on=keys,how='left',validate='many_to_one')
    if linked.lower_code.isna().any(): raise ValueError('missing scored supplier')
    full=[]
    for side,values in [('lower',1-linked.upper_weight),('upper',linked.upper_weight)]:
        part=linked.assign(database=linked[f'{side}_database'], supplier=linked[f'{side}_code'], demand=linked.scheduled_amount*values)
        full.append(part[['database','supplier','demand','phase','equipment','event_year']])
    selected=['phase','equipment','database','supplier','event_year']
    return pd.concat(full).groupby(selected,as_index=False,dropna=False).demand.sum().loc[lambda x:x.demand.ne(0)],bio

def solve(matrix, demands, kernels):
    with TemporaryDirectory(prefix='crm-forward-') as temp:
        t=Path(temp)
        sparse.save_npz(t/'matrix.npz',matrix,compressed=False)
        np.savez(t/'right.npz',demands=demands,kernels=kernels)
        subprocess.run([solver,'-B','-m','dev.stem_construction_metals.lifecycle_linear_solver',temp],check=True)
        with np.load(t/'solution.npz') as z:
            supply=z['supply']
            adjoint=z['adjoint']
    residual=matrix@supply-demands
    error=np.max(np.max(np.abs(residual),axis=0)/(float(abs(matrix).sum(axis=1).max())*
                     np.max(np.abs(supply),axis=0)+np.max(np.abs(demands),axis=0)+1e-24))
    if error>1e-12 or not np.isfinite(supply).all(): raise ValueError(f'invalid solve {error}')
    mismatch=np.max(np.abs(kernels.T@supply-adjoint.T@demands) /
                    (np.abs(kernels.T)@np.abs(supply)+np.abs(adjoint.T)@np.abs(demands)+1e-24))
    if mismatch>1e-8: raise ValueError(f'forward vs adjoint mismatch {mismatch}')
    return supply,adjoint,error,mismatch

def resource_rows(lca, flows, label):
    definitions=methods.get(label,[{'name':label,'categories':'natural resource::in ground','amount':1.,'unit':'kilogram'}])
    coeffs=np.zeros(lca.technosphere_matrix.shape[0])
    for definition in definitions:
        flow=[p for p,n in flows.items() if n['name']==definition['name'] and tuple(n['categories'])==tuple(definition['categories'].split('::')) and n['unit']==definition['unit']]
        if not flow: continue
        coeffs+=definition['amount']*np.asarray(lca.biosphere_matrix[flow].sum(axis=0)).ravel()
    return coeffs

totals, details, asset_rows, audit, lineage, annual, routes, product_checks = ([] for _ in range(8))
for n in args.scenarios:
    scenario=f'SPS{n}_bas0'
    demand,bio=scheduled(scenario)
    # Include separate foreground biosphere flows in the extraction reconciliation.
    for label in RESOURCE:
        definitions=methods.get(label,[{'name':label,'categories':'natural resource::in ground','amount':1.,'unit':'kilogram'}])
        for x in definitions:
            select=bio.loc[bio.name.eq(x['name']) & bio.unit.eq(x['unit'])]
            for r in select.itertuples(index=False):
                flow=bd.get_node(database=r.biosphere_database,code=r.code)
                if tuple(flow['categories'])==tuple(x['categories'].split('::')):
                    totals.append((scenario,r.biosphere_database,r.phase,label,'resource flow',r.scheduled_amount*x['amount']))
                    annual.append((scenario,r.event_year,r.phase,label,'resource flow',r.scheduled_amount*x['amount']))
    for database,rows in demand.groupby('database'):
        ids={c:bd.get_node(database=database,code=c).id for c in rows.supplier.unique()}
        lca=LCA({next(iter(ids.values())):1})
        lca.load_lci_data()
        if lca.dicts.activity!=lca.dicts.product: raise ValueError('unaligned activity-product positions')
        matrix=lca.technosphere_matrix.tocsc().astype(float)
        meta={x['position']:x for x in get_flow_matrix_positions(lca.dicts.activity)}
        flow={x['position']:x for x in get_flow_matrix_positions(lca.dicts.biosphere)}
        d=np.zeros((matrix.shape[0],len(PHASES)))
        codes={code:lca.dicts.product[node] for code,node in ids.items()}
        rows=rows.assign(position=rows.supplier.map(codes),col=rows.phase.map({p:i for i,p in enumerate(PHASES)}))
        np.add.at(d,(rows.position.to_numpy(),rows.col.to_numpy()),rows.demand.to_numpy())
        prod=matrix.tocsr(copy=True)
        prod.setdiag(0)
        prod.eliminate_zeros()
        kernels = {('resource flow',label):resource_rows(lca,flow,label) for label in RESOURCE}
        product_pools = {}
        for label,(supplier,consumer) in PRODUCT.items():
            considered=[i for i,x in meta.items() if re.search(supplier,x['reference product'],re.I) and x['unit']=='kilogram']
            pool=set(considered)
            product_pools[label] = pool if consumer is None else set()
            by_consumer=np.zeros(matrix.shape[0])
            for i in considered:
                start,end=prod.indptr[i:i+2]
                for j,amount in zip(prod.indices[start:end],prod.data[start:end],strict=True):
                    if j in pool or amount>=0: continue
                    if consumer is not None and not re.search(consumer,meta[j]['name'],re.I): continue
                    by_consumer[j]-=amount
            kernels['named technosphere inputs',label] = by_consumer
        refineries = {}
        for location in ('ZA', 'RU'):
            nodes = [i for i, x in meta.items() if x['reference product'].casefold() == 'ruthenium'
                     and x['location'] == location and x['name'] == 'platinum group metal, extraction and refinery operations'
                     and x['unit'] == 'kilogram']
            if len(nodes) != 1 or not np.isclose(matrix[nodes[0], nodes[0]], 1):
                raise ValueError(f'Invalid refinery identity in {database}/{location}')
            refineries[location] = nodes[0]
        controls = np.zeros((matrix.shape[0], 2))
        controls[list(refineries.values()), [0, 1]] = 1
        supply,adjoint,error,mismatch=solve(matrix,np.column_stack((d,controls)),np.column_stack(list(kernels.values())))
        ruthenium = kernels['resource flow','Ruthenium']
        for (location, i), control in zip(refineries.items(), supply[:, 3:].T, strict=True):
            factor = float(ruthenium @ control)
            if factor <= 0:
                raise ValueError(f'No extraction from {database}/{location}')
            routes.append((scenario,database,location,meta[i]['name'],meta[i]['reference product'],factor))
        supply = supply[:, :3]
        for k,((boundary,label),coeff) in enumerate(kernels.items()):
            values=coeff[:,None]*supply
            pool=list(product_pools.get(label,()))
            for col,phase in enumerate(PHASES):
                totals.append((scenario,database,phase,label,boundary,values[:,col].sum()+d[pool,col].sum()))
            for j in np.flatnonzero(values.any(axis=1)):
                if boundary=='resource flow':
                    details.append((scenario,database,label,meta[j]['name'],meta[j]['reference product'],meta[j]['location'],float(coeff[j]),float(values[j].sum())))
                else:
                    lineage.append((scenario,database,label,meta[j]['name'],meta[j]['reference product'],meta[j]['location'],float(values[j].sum())))
            impact=rows.assign(kg=rows.demand*(adjoint[rows.position,k]+rows.position.isin(pool)))
            calendar = impact.groupby(['event_year','phase'],as_index=False,dropna=False).kg.sum()
            if pool:
                total = values.sum() + d[pool].sum()
            else:
                total = values.sum()
            np.testing.assert_allclose(calendar.kg.sum(), total, rtol=1e-8, atol=1e-9)
            annual.extend((scenario,r.event_year,r.phase,label,boundary,r.kg) for r in calendar.itertuples(index=False))
            for rec in impact.groupby(['phase','equipment'],as_index=False).kg.sum().itertuples(index=False):
                if rec.kg != 0:
                    asset_rows.append((scenario,database,rec.phase,rec.equipment,label,boundary,rec.kg))
            if boundary=='named technosphere inputs':
                product_checks.append((scenario,database,label,int(np.count_nonzero(coeff)),len(pool)))
        audit.append((scenario,database,error,mismatch))
        print(f'{database}: {len(ids)} dated or undated suppliers, backward error {error:.2e}',flush=True)
pd.DataFrame(totals,columns=['scenario','edition','phase','material_or_proxy','measured_at','kg']).to_csv(root/'candidate_crm_quantities_by_edition.csv',index=False)
pd.DataFrame(details,columns=['scenario','edition','material','contributor','reference_product','location','direct_kg_per_activity_unit','contribution_kg']).to_csv(root/'extraction_contributions.csv.gz',index=False,compression='gzip')
pd.DataFrame(lineage,columns=['scenario','edition','material_or_proxy','consumer','reference_product','location','contribution_kg']).to_csv(root/'candidate_crm_consumers.csv.gz',index=False,compression='gzip')
pd.DataFrame(audit,columns=['scenario','edition','maximum_normwise_backward_error','max_relative_forward_adjoint_error']).to_csv(root/'commodity_solve_checks.csv',index=False)
pd.DataFrame(asset_rows,columns=['scenario','edition','phase','equipment','material_or_proxy','measured_at','kg']).to_csv(root/'quantities_by_equipment.csv.gz',index=False,compression='gzip')

a = pd.DataFrame(annual,columns=['scenario','year','phase','material_or_proxy','boundary','kg'])
a.groupby(list(a.columns[:-1]),dropna=False,as_index=False).kg.sum().to_csv(root/'calendar_scores.csv',index=False)
pd.DataFrame(routes,columns=['scenario','database','location','provider','product','kg_extraction_per_kg_refined']).to_csv(root/'ru_refinery_controls.csv',index=False)
pd.DataFrame(product_checks,columns=['scenario','database','material_or_proxy','consumer_columns','ungated_product_rows']).to_csv(root/'product_checks.csv',index=False)
